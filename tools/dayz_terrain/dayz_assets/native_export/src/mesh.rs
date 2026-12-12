use anyhow::{Context, Result, ensure};
use dayzmake_core::p3d::{Face, LOD, Point, Tagg, Vertex};
use serde::Serialize;
use std::borrow::Cow;
use std::collections::{BTreeMap, BTreeSet};

pub const GEOMETRY: f32 = 1e13;
pub const ROADWAY: f32 = 3e15;
pub const VIEW: f32 = 6e15;
pub const FIRE: f32 = 7e15;
const FLAG_NORMAL: u32 = 0x0200_0000;
const COALESCE_EPSILON: f64 = 0.00001;
pub type Position = [f32; 3];
type Key = [u32; 3];
pub type FaceSignature = (String, String, Vec<Key>);
type EdgeSignature = [Key; 2];

pub struct Mesh {
    pub points: Vec<Position>,
    pub faces: Vec<Vec<usize>>,
}

fn difference(a: Position, b: Position) -> [f64; 3] {
    std::array::from_fn(|i| f64::from(a[i]) - f64::from(b[i]))
}

fn cross(a: [f64; 3], b: [f64; 3]) -> [f64; 3] {
    [
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    ]
}

pub(crate) fn zero_area_triangle(a: Position, b: Position, c: Position) -> bool {
    cross(difference(b, a), difference(c, a)) == [0.; 3]
}

fn dot(a: [f64; 3], b: [f64; 3]) -> f64 {
    a.into_iter().zip(b).map(|(x, y)| x * y).sum()
}

fn key(p: Position) -> Key {
    p.map(|x| if x == 0. { 0 } else { x.to_bits() })
}

// Orthonormal roof frame: U follows the horizontal eave/contour, V runs
// uphill along the roof plane. Two metres in 3D equals one texture repeat.
// The handedness change of the source coordinate system does not change UVs.
fn roof_tile_uv([east, up, north]: Position, mut normal: [f64; 3]) -> Result<(f32, f32)> {
    if normal[1] < 0. {
        normal = normal.map(|x| -x);
    }
    let [x, y, z] = normal;
    ensure!(y > 0.17, "Procedural roof mapping expects a roof-facing plane");
    let h = x.hypot(z);
    if h <= 1e-6 {
        return Ok((east / 2., -north / 2.));
    }
    let ge = -x / h;
    let gn = -z / h;
    let (e, u, n) = (f64::from(east), f64::from(up), f64::from(north));
    Ok((((gn * e - ge * n) / 2.) as f32,
        (-(y * (ge * e + gn * n) + h * u) / 2.) as f32))
}


// Keep the dominant-axis texture orientation, but project its basis onto
// the actual face plane to retain physical scale on rotated walls and trim.
fn finish_tile_frame(normal: [f64; 3]) -> ([f64; 3], [f64; 3]) {
    let [x, y, z] = normal;
    // Match the source preview's deterministic priority near component ties.
    // Tiny normal perturbations must not mirror a nearly coplanar finish.
    const AXIS_TIE: f64 = 1e-5;
    let (u_axis, v_axis) = if y.abs() + AXIS_TIE >= x.abs().max(z.abs()) {
        ([1., 0., 0.], [0., 0., -1.])
    } else if x.abs() + AXIS_TIE >= z.abs() {
        ([0., 0., 1.], [0., -1., 0.])
    } else {
        ([1., 0., 0.], [0., -1., 0.])
    };
    let u: [f64; 3] = std::array::from_fn(|i| u_axis[i] - dot(u_axis, normal) * normal[i]);
    let u = u.map(|x| x / dot(u, u).sqrt());
    let v = cross(normal, u);
    let v = if dot(v, v_axis) < 0. { v.map(|x| -x) } else { v };
    (u, v)
}

fn finish_tile_uv(p: Position, (u, v): ([f64; 3], [f64; 3])) -> (f32, f32) {
    let p = p.map(f64::from);
    ((dot(p, u) / 2.) as f32, (dot(p, v) / 2.) as f32)
}

// Validate the actual generated corner UVs, not just the projection formula.
// All corner pairs (including a merged quad's diagonals) must retain their
// 3D distance at a two-metre repeat. Allow sub-millimetre f32 roundoff.
fn check_surface_face_uv(lod: &LOD, face: &Face) -> Result<()> {
    for (i, a) in face.vertices.iter().enumerate() {
        let pa = lod.points.get(a.point_index as usize).context("Surface UV point index")?.coords;
        ensure!(a.uv.0.is_finite() && a.uv.1.is_finite(), "Nonfinite surface UV");
        for b in &face.vertices[i + 1..] {
            let pb = lod.points.get(b.point_index as usize).context("Surface UV point index")?.coords;
            let delta = difference([pa.0, pa.1, pa.2], [pb.0, pb.1, pb.2]);
            let metres = dot(delta, delta).sqrt();
            let mapped_metres = 2. * (f64::from(a.uv.0) - f64::from(b.uv.0))
                .hypot(f64::from(a.uv.1) - f64::from(b.uv.1));
            ensure!((mapped_metres - metres).abs() <= 0.0005,
                    "Surface UV metric mismatch: {mapped_metres} mapped metres vs {metres} surface metres");
        }
    }
    Ok(())
}

impl Mesh {
    pub fn from_source(points: Vec<Position>, faces: Vec<Vec<usize>>) -> Result<Self> {
        ensure!(
            points.len() <= u16::MAX as usize
                && faces.len() <= u16::MAX as usize
                && points
                    .iter()
                    .flatten()
                    .all(|x| x.is_finite() && x.abs() <= 1000.),
            "Invalid local model coordinates or mesh size"
        );
        let points = points.into_iter().map(|[e, n, h]| [e, h, n]).collect();
        let mesh = Self { points, faces };
        for face in &mesh.faces {
            ensure!(
                (3..=4).contains(&face.len())
                    && face.iter().all(|&index| index < mesh.points.len())
                    && face.iter().copied().collect::<BTreeSet<_>>().len() == face.len(),
                "Invalid model face indices"
            );
            mesh.normal(face)?;
        }
        Ok(mesh)
    }

    fn normal(&self, face: &[usize]) -> Result<[f64; 3]> {
        let first = self.points[face[0]];
        let left = difference(self.points[face[1]], first);
        let right = difference(self.points[face[2]], first);
        let normal = cross(left, right);
        let size = dot(normal, normal).sqrt();
        ensure!(size > 1e-10, "Degenerate source face");
        let unit = normal.map(|x| x / size);
        ensure!(
            face.iter()
                .all(|&index| dot(unit, difference(self.points[index], first)).abs() <= 1e-4),
            "Source quad is not planar"
        );
        // A planar quad can still be concave, self-intersecting or have a
        // collapsed corner. A single normal is not enough to validate it.
        if face.len() == 4 {
            ensure!(
                (0..4).all(|i| {
                    let a = self.points[face[i]];
                    let b = self.points[face[(i + 1) % 4]];
                    let c = self.points[face[(i + 2) % 4]];
                    dot(unit, cross(difference(b, a), difference(c, b))) > 1e-10
                }),
                "Source quad is not strictly convex or consistently wound"
            );
        }
        Ok(unit)
    }

    pub fn append(&self, lod: &mut LOD, texture: &str, upward_native: bool) -> Result<()> {
        self.append_mapped(lod, texture, upward_native, None, "")
    }

    pub fn append_mapped(&self, lod: &mut LOD, texture: &str, upward_native: bool,
                         roof_bounds: Option<[f32; 4]>, shader: &str) -> Result<()> {
        self.append_mapped_with_roof_uv(lod, texture, upward_native, roof_bounds, shader, false)
    }

    pub fn append_mapped_with_roof_uv(&self, lod: &mut LOD, texture: &str, upward_native: bool,
                         roof_bounds: Option<[f32; 4]>, shader: &str, roof_uv: bool) -> Result<()> {
        self.append_mapped_with_finish_uv(lod, texture, upward_native, roof_bounds, shader, roof_uv, false)
    }

    pub fn append_mapped_with_finish_uv(&self, lod: &mut LOD, texture: &str, upward_native: bool,
                         roof_bounds: Option<[f32; 4]>, shader: &str, roof_uv: bool,
                         transom_uv: bool) -> Result<()> {
        ensure!(!roof_uv || (roof_bounds.is_none() && !upward_native),
                "Physical roof UVs are only for procedural visual surfaces");
        ensure!(!transom_uv || (!roof_uv && roof_bounds.is_none() && !upward_native
                && texture.contains("_finish_wood_")),
                "Horizontal transom UVs require a static wood finish");
        let offset = lod.points.len() as u32;
        lod.points.extend(self.points.iter().map(|&[x, y, z]| {
            let mut point = Point::new();
            point.coords = (x, y, z);
            point.flags = FLAG_NORMAL;
            point
        }));
        for indices in &self.faces {
            let [x, y, z] = self.normal(indices)?;
            // Blender and the tested bridge writer both use down-facing Roadway source
            // winding in MLOD. Binarize flips this for the native upward Roadway LOD.
            ensure!(
                !upward_native || y < 0.,
                "Roadway source winding is reversed"
            );
            let normal_index = lod.face_normals.len() as u32;
            lod.face_normals.push((x as f32, y as f32, z as f32));
            let mut face = Face::new();
            face.texture = texture.to_owned();
            face.material = shader.to_owned();
            // The plane basis depends on the face, not the corner.
            let finish_frame = (roof_bounds.is_none() && !roof_uv
                && (texture.contains("_finish_") || texture.contains("_door_")))
                .then(|| {
                    let (u, v) = finish_tile_frame([x, y, z]);
                    // Preview rotates (U,V) -> (-V,U); native V has the
                    // opposite sign, hence the corresponding native frame.
                    if transom_uv && y.abs() < 0.5 { (v, u.map(|x| -x)) } else { (u, v) }
                });
            for &index in indices {
                let mut vertex = Vertex::new();
                vertex.normal_index = normal_index;
                vertex.point_index = offset + index as u32;
                if let Some([west, south, east, north]) = roof_bounds {
                    ensure!(east > west && north > south, "Invalid roof image bounds");
                    let [x, _, z] = self.points[index];
                    vertex.uv = ((x - west) / (east - west), (north - z) / (north - south));
                } else if roof_uv {
                    vertex.uv = roof_tile_uv(self.points[index], [x, y, z])?;
                } else if let Some(frame) = finish_frame {
                    vertex.uv = finish_tile_uv(self.points[index], frame);
                } else if texture.ends_with("_co.paa") && !upward_native {
                    // Tile in metres along the surveyed facade and vertically, including the far LOD.
                    let [east, height, north] = self.points[index];
                    let horizontal = x.hypot(z);
                    ensure!(horizontal > 0.5, "Facade mapping expects a vertical wall");
                    vertex.uv = (((east as f64 * z - north as f64 * x) / horizontal / 2.) as f32,
                                 -height / 2.);
                }
                face.vertices.push(vertex);
            }
            if roof_uv || (roof_bounds.is_none() && (texture.contains("_finish_") || texture.contains("_door_"))) {
                check_surface_face_uv(lod, &face)?;
            }
            lod.faces.push(face);
        }
        Ok(())
    }

    fn coplanar_quad(
        &self,
        a: &[usize],
        b: &[usize],
        a_edge: usize,
        b_edge: usize,
    ) -> Option<Vec<usize>> {
        let point = |index: usize| key(self.points[index]);
        let s = a[a_edge];
        let t = a[(a_edge + 1) % 3];
        if point(s) != point(b[(b_edge + 1) % 3]) || point(t) != point(b[b_edge]) {
            return None;
        }
        let quad = vec![s, b[(b_edge + 2) % 3], t, a[(a_edge + 2) % 3]];
        if quad
            .iter()
            .map(|&i| point(i))
            .collect::<BTreeSet<_>>()
            .len()
            != 4
        {
            return None;
        }
        let normal = self.normal(a).ok()?;
        let same_direction = dot(normal, self.normal(b).ok()?) >= 0.999_999_99;
        let plane = quad.iter().all(|&index| {
            dot(normal, difference(self.points[index], self.points[s])).abs() < COALESCE_EPSILON
        });
        let positive_corners = (0..4).all(|i| {
            let a = self.points[quad[i]];
            let b = self.points[quad[(i + 1) % 4]];
            let c = self.points[quad[(i + 2) % 4]];
            dot(normal, cross(difference(b, a), difference(c, b))) > 1e-9
        });
        // A short edge can make the new face's normal less stable than the two
        // source triangle normals. Keep both triangles if the writer rejects it.
        (same_direction && plane && positive_corners && self.normal(&quad).is_ok()).then_some(quad)
    }

    pub fn coalesce_planar_pairs(&self) -> Self {
        let mut edges = BTreeMap::<(Key, Key), Vec<(usize, usize)>>::new();
        for (index, face) in self
            .faces
            .iter()
            .enumerate()
            .filter(|(_, face)| face.len() == 3)
        {
            for edge in 0..3 {
                let a = key(self.points[face[edge]]);
                let b = key(self.points[face[(edge + 1) % 3]]);
                edges
                    .entry((a.min(b), a.max(b)))
                    .or_default()
                    .push((index, edge));
            }
        }
        let mut used = vec![false; self.faces.len()];
        let mut faces = Vec::new();
        for records in edges.values() {
            let [(a, ae), (b, be)] = records.as_slice() else {
                continue;
            };
            if !used[*a]
                && !used[*b]
                && let Some(face) = self.coplanar_quad(&self.faces[*a], &self.faces[*b], *ae, *be)
            {
                faces.push(face);
                used[*a] = true;
                used[*b] = true;
            }
        }
        faces.extend(
            self.faces
                .iter()
                .zip(used)
                .filter_map(|(face, used)| (!used).then_some(face.clone())),
        );
        Self {
            points: self.points.clone(),
            faces,
        }
    }
}

fn signed_side(a: [f32; 2], b: [f32; 2], point: [f32; 2]) -> f64 {
    let [ax, ay] = a.map(f64::from);
    let [bx, by] = b.map(f64::from);
    let [x, y] = point.map(f64::from);
    (bx - ax) * (y - ay) - (by - ay) * (x - ax)
}

fn outline_edges(outline: &[[f32; 2]]) -> impl Iterator<Item = ([f32; 2], [f32; 2])> + '_ {
    let points = outline.iter().copied();
    points.clone().zip(points.cycle().skip(1))
}

fn prism(outline: &[[f32; 2]], [bottom, top]: [f32; 2]) -> Result<(Mesh, bool)> {
    let count = outline.len();
    ensure!(
        (3..=64).contains(&count) && bottom.is_finite() && top.is_finite() && top > bottom,
        "Collision needs a nonempty convex prism"
    );
    let clockwise = signed_side(outline[0], outline[1], outline[2]) < -1e-10;
    let winding = if clockwise { -1. } else { 1. };
    for (i, (a, b)) in outline_edges(outline).enumerate() {
        let c = outline[(i + 2) % count];
        ensure!(
            winding * signed_side(a, b, c) > 1e-10,
            "Collision outline is nonconvex or has an ambiguous corner"
        );
        ensure!(
            outline
                .iter()
                .all(|&point| winding * signed_side(a, b, point) >= -1e-10),
            "Collision outline crosses a supporting edge"
        );
    }
    let outline = if clockwise {
        let mut points = outline.to_vec();
        points[1..].reverse();
        Cow::Owned(points)
    } else {
        Cow::Borrowed(outline)
    };
    let points = [bottom, top]
        .into_iter()
        .flat_map(|h| outline.iter().map(move |&[e, n]| [e, n, h]))
        .collect();
    let mut faces = Vec::new();
    for i in 1..count - 1 {
        faces.extend([vec![0, i + 1, i], vec![count, count + i, count + i + 1]]);
    }
    for i in 0..count {
        let j = (i + 1) % count;
        faces.extend([vec![i, j, count + j], vec![i, count + j, count + i]]);
    }
    Ok((Mesh::from_source(points, faces)?, clockwise))
}

pub fn sloped_roof_slab(top: [Position; 3], thickness: f32) -> Result<Mesh> {
    ensure!(
        thickness.is_finite() && thickness > 0.,
        "Invalid roof collision thickness"
    );
    ensure!(
        top.iter()
            .flatten()
            .all(|value| value.is_finite() && value.abs() <= 1000.),
        "Invalid measured roof coordinates"
    );
    let outline = top.map(|[e, n, _]| [e, n]);
    let (mut shell, _) = prism(&outline, [0., thickness])?;
    for (index, point) in shell.points.iter_mut().enumerate() {
        let measured = top
            .iter()
            .find(|[e, n, _]| *e == point[0] && *n == point[2])
            .context("Prism corner does not match the measured roof")?;
        point[1] = if index < top.len() {
            measured[2] - thickness
        } else {
            measured[2]
        };
    }
    for face in &shell.faces {
        shell.normal(face)?;
    }
    Ok(shell)
}

/// A convex prism extruded horizontally from a surveyed vertical triangle.
pub fn extruded_wall_triangle(mut front: [Position;3], inward: [f32;2], thickness: f32) -> Result<Mesh> {
    let n = [f64::from(inward[0]), f64::from(inward[1]), 0.];
    ensure!(n.iter().all(|x| x.is_finite())
            && (dot(n,n)-1.).abs() < 1e-5
            && thickness.is_finite() && thickness > 0.01 && thickness <= 1.,
            "Invalid wall collision extrusion");
    let face_normal = cross(difference(front[1],front[0]),difference(front[2],front[0]));
    let area2 = dot(face_normal,face_normal).sqrt();
    ensure!(area2 > 1e-6 && (dot(face_normal,n).abs()/area2-1.).abs() < 1e-4,
            "Wall wedge triangle is not perpendicular to extrusion");
    if dot(face_normal,n)>0. { front.swap(1,2); }
    let mut points = front.to_vec();
    points.extend(front.iter().map(|p| [p[0]+inward[0]*thickness,p[1]+inward[1]*thickness,p[2]]));
    let faces = vec![vec![0,1,2],vec![3,5,4],
                     vec![0,3,4],vec![0,4,1],vec![1,4,5],vec![1,5,2],
                     vec![2,5,3],vec![2,3,0]];
    let mesh = Mesh::from_source(points,faces)?;
    // Source winding is outward; the engine's axis exchange reverses it.
    for face in &mesh.faces {
        let normal=mesh.normal(face)?;
        ensure!(mesh.points.iter().all(|&p| dot(normal,difference(p,mesh.points[face[0]])) >= -0.0001),
                "Wall wedge is not a closed convex solid");
    }
    Ok(mesh)
}

fn exact_collinear(points: [[f32; 2]; 3]) -> bool {
    // Power-of-two scaling is lossless for finite f32 coordinates. Admit
    // only integral results bounded by 2^50, so the i128 determinant is
    // exact and neither multiplication can overflow.
    const SCALE: f64 = (1_u64 << 40) as f64;
    let scaled = points.map(|point| point.map(|coordinate| f64::from(coordinate) * SCALE));
    if !scaled
        .iter()
        .flatten()
        .all(|coordinate| coordinate.abs() <= 1024. * SCALE && coordinate.fract() == 0.)
    {
        return false;
    }
    let [[ax, ay], [bx, by], [cx, cy]] = scaled.map(|point| point.map(|value| value as i128));
    (bx - ax) * (cy - ay) == (by - ay) * (cx - ax)
}

fn collapsed_triangle(outline: &[[f32; 2]]) -> Option<[[f32; 2]; 2]> {
    let [a, b, c] = *outline else {
        return None;
    };
    if a == b && b != c {
        Some([a, c])
    } else if a != b && (a == c || b == c) {
        Some([a, b])
    } else {
        // Survey rounding can put three distinct corners on a common line.
        // Select the segment extremes using exact coordinates. A nearly
        // collinear turn does not prove a collapse.
        let varying_axis = if a[0] == b[0] && b[0] == c[0] {
            1
        } else if a[1] == b[1] && b[1] == c[1] || exact_collinear([a, b, c]) {
            0
        } else {
            return None;
        };
        let mut points = [a, b, c];
        if !points
            .iter()
            .flatten()
            .all(|coordinate| coordinate.is_finite())
        {
            return None;
        }
        points.sort_by(|left, right| left[varying_axis].total_cmp(&right[varying_axis]));
        let [start, _, end] = points;
        (start != end).then_some([start, end])
    }
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ReversedRing {
    source_component_index: usize,
    source_vertex_indices: Vec<usize>,
}

pub struct CollisionChanges {
    pub covered_collapses: Vec<[usize; 2]>,
    pub reversed_rings: Vec<ReversedRing>,
}

pub struct CollisionParts {
    pub solids: Vec<Mesh>,
    pub changes: CollisionChanges,
}

pub fn collision_parts(outlines: &[Vec<[f32; 2]>], limits: &[[f32; 2]]) -> Result<CollisionParts> {
    // zip would silently discard a collision component or height interval.
    ensure!(outlines.len() == limits.len(), "Collision outline and height counts differ");
    let mut solids = Vec::new();
    let mut solid_indices = Vec::new();
    let mut collapsed = Vec::new();
    let mut reversed_rings = Vec::new();
    for (i, (outline, &[low, high])) in outlines.iter().zip(limits).enumerate() {
        match collapsed_triangle(outline) {
            Some(segment) if low.is_finite() && high.is_finite() && low < high => {
                collapsed.push((i, segment));
            }
            _ => {
                let (solid, clockwise) = prism(outline, [low, high])
                    .with_context(|| format!("Collision component {i}"))?;
                solids.push(solid);
                let winding = if clockwise { -1. } else { 1. };
                solid_indices.push((i, winding));
                if clockwise {
                    reversed_rings.push(ReversedRing {
                        source_component_index: i,
                        source_vertex_indices: std::iter::once(0)
                            .chain((1..outline.len()).rev())
                            .collect(),
                    });
                }
            }
        }
    }
    let mut covered_collapses = Vec::new();
    for (i, segment) in collapsed {
        let [low, high] = limits[i];
        // A convex prism containing both endpoints over the entire height
        // also contains the whole zero-width collision component.
        let cover = solid_indices
            .iter()
            .copied()
            .find(|&(j, winding)| {
                let [cover_low, cover_high] = limits[j];
                cover_low <= low
                    && cover_high >= high
                    && outline_edges(&outlines[j]).all(|(a, b)| {
                        segment
                            .iter()
                            .all(|&p| winding * signed_side(a, b, p) >= 0.)
                    })
            })
            .map(|(index, _)| index)
            .with_context(|| format!("Collapsed collision component {i} has no covering solid"))?;
        covered_collapses.push([i, cover]);
    }
    Ok(CollisionParts {
        solids,
        changes: CollisionChanges {
            covered_collapses,
            reversed_rings,
        },
    })
}

fn property(name: &str, value: &str) -> Tagg {
    let mut payload = vec![0; 128];
    payload[..name.len()].copy_from_slice(name.as_bytes());
    payload[64..64 + value.len()].copy_from_slice(value.as_bytes());
    Tagg::new(1, "#Property#", payload)
}

pub fn flat_shading(lod: &mut LOD) {
    let mut edges = BTreeMap::<[u32; 2], usize>::new();
    for face in &lod.faces {
        let points = face.vertices.iter().map(|vertex| vertex.point_index);
        for (a, b) in points.clone().zip(points.cycle().skip(1)) {
            *edges.entry([a.min(b), a.max(b)]).or_default() += 1;
        }
    }
    let payload: Vec<u8> = edges
        .into_iter()
        .filter(|&(_, count)| count > 1)
        .flat_map(|(edge, _)| edge.into_iter().flat_map(u32::to_le_bytes))
        .collect();
    // At a shared edge the Blender exporter separates flat normals. A boundary
    // edge already has only one adjacent face and has no sharpness entry.
    lod.taggs.push(Tagg::new(1, "#SharpEdges#", payload));
}

pub fn sharp_signatures(lod: &LOD) -> Result<Vec<EdgeSignature>> {
    let Some(tag) = lod.taggs.iter().find(|tag| tag.name == "#SharpEdges#") else {
        return Ok(Vec::new());
    };
    ensure!(tag.data.len() % 8 == 0, "Invalid MLOD sharp edges");
    let mut edges = Vec::new();
    for pair in tag.data.chunks_exact(8) {
        let mut endpoints = [[0; 3]; 2];
        for (endpoint, bytes) in endpoints.iter_mut().zip(pair.chunks_exact(4)) {
            let index = u32::from_le_bytes(bytes.try_into().unwrap()) as usize;
            let (x, y, z) = lod
                .points
                .get(index)
                .context("Invalid sharp edge point index")?
                .coords;
            *endpoint = key([x, y, z]);
        }
        endpoints.sort_unstable();
        edges.push(endpoints);
    }
    edges.sort_unstable();
    Ok(edges)
}

pub fn collision(resolution: f32, components: &[Mesh]) -> Result<LOD> {
    ensure!(!components.is_empty() && components.iter().all(|mesh| !mesh.points.is_empty() && !mesh.faces.is_empty()),
            "Collision LOD requires nonempty solid components");
    let mut lod = LOD::new(resolution);
    for (index, mesh) in components.iter().enumerate() {
        // Every solid must be watertight and consistently wound. Checking
        // individual faces alone admits open shells and reversed triangles.
        let mut edges = BTreeMap::<[usize; 2], (usize, i32, usize)>::new();
        let mut neighbours = vec![Vec::new(); mesh.faces.len()];
        let mut referenced = vec![false; mesh.points.len()];
        for (face_index, face) in mesh.faces.iter().enumerate() {
            ensure!((3..=4).contains(&face.len())
                    && face.iter().all(|&i| i < mesh.points.len())
                    && face.iter().copied().collect::<BTreeSet<_>>().len() == face.len(),
                    "Collision component {index} has invalid face indices");
            for &i in face { referenced[i] = true; }
            for (&a, &b) in face.iter().zip(face.iter().cycle().skip(1)) {
                let (count, direction, first_face) = edges.entry([a.min(b), a.max(b)])
                    .or_insert((0, 0, face_index));
                if *count == 1 {
                    neighbours[*first_face].push(face_index);
                    neighbours[face_index].push(*first_face);
                }
                *count += 1;
                *direction += if a < b { 1 } else { -1 };
            }
        }
        ensure!(edges.values().all(|&(count, direction, _)| count == 2 && direction == 0),
                "Collision component {index} is not a closed consistently wound shell");
        ensure!(referenced.into_iter().all(|used| used),
                "Collision component {index} has unreferenced points");
        // A named convex component must contain exactly one edge-connected
        // shell. Coincident closed copies otherwise pass the supporting
        // plane and signed volume checks while doubling the collision mesh.
        let mut visited = vec![false; mesh.faces.len()];
        let mut pending = vec![0];
        visited[0] = true;
        while let Some(face) = pending.pop() {
            for &other in &neighbours[face] {
                if !visited[other] {
                    visited[other] = true;
                    pending.push(other);
                }
            }
        }
        ensure!(visited.into_iter().all(|seen| seen),
                "Collision component {index} has disconnected shells");
        // Source outward winding becomes inward-facing after the E/N/H
        // to E/H/N axis swap. Every face must support the entire convex
        // component on its positive side (within f32 coordinate roundoff).
        // Closed, consistently wound meshes alone can still be concave.
        let reference = mesh.points[0];
        let mut signed_volume_six = 0.0;
        for face in &mesh.faces {
            let normal = mesh.normal(face)?;
            let origin = mesh.points[face[0]];
            ensure!(mesh.points.iter().all(|&p| dot(normal, difference(p, origin)) >= -0.0001),
                    "Collision component {index} is nonconvex or has reversed shell winding");
            // Triangulate each face about its first corner. Using a local
            // reference avoids cancellation from distant model coordinates.
            let a = difference(origin, reference);
            for triangle in face[1..].windows(2) {
                let b = difference(mesh.points[triangle[0]], reference);
                let c = difference(mesh.points[triangle[1]], reference);
                signed_volume_six += dot(a, cross(b, c));
            }
        }
        // Opposite coincident faces can satisfy both edge and plane checks,
        // but do not enclose a physical solid. Native winding is inward.
        ensure!(signed_volume_six.is_finite() && signed_volume_six < 0.0,
                "Collision component {index} does not enclose a positive volume");
        mesh.append(&mut lod, "", false)?;
    }
    let (mut vertex_offset, mut face_offset) = (0, lod.points.len());
    for (i, mesh) in components.iter().enumerate() {
        let mut weights = vec![0; lod.points.len() + lod.faces.len()];
        weights[vertex_offset..vertex_offset + mesh.points.len()].fill(1);
        weights[face_offset..face_offset + mesh.faces.len()].fill(1);
        lod.taggs
            .push(Tagg::new(1, format!("component{:02}", i + 1), weights));
        vertex_offset += mesh.points.len();
        face_offset += mesh.faces.len();
    }
    lod.taggs.extend([
        property("class", "house"),
        property("map", "house"),
        property("autocenter", "0"),
    ]);
    if resolution == GEOMETRY {
        let mass = (1000. / lod.points.len() as f32).to_le_bytes();
        lod.taggs
            .push(Tagg::new(1, "#Mass#", mass.repeat(lod.points.len())));
    }
    Ok(lod)
}

pub fn face_signature(lod: &LOD, face: &Face) -> Result<FaceSignature> {
    let mut corners = face
        .vertices
        .iter()
        .map(|v| {
            let (x, y, z) = lod
                .points
                .get(v.point_index as usize)
                .context("Bad output point index")?
                .coords;
            Ok(key([x, y, z]))
        })
        .collect::<Result<Vec<_>>>()?;
    let first = corners
        .iter()
        .enumerate()
        .min_by_key(|(_, point)| **point)
        .context("Empty model face")?
        .0;
    corners.rotate_left(first);
    Ok((
        face.texture.to_ascii_lowercase(),
        face.material.to_ascii_lowercase(),
        corners,
    ))
}

pub fn signatures(lod: &LOD) -> Result<Vec<FaceSignature>> {
    let mut faces = lod
        .faces
        .iter()
        .map(|face| face_signature(lod, face))
        .collect::<Result<Vec<_>>>()?;
    faces.sort_unstable();
    Ok(faces)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn procedural_roof_uv_preserves_metric_scale_and_winding() {
        // 4 m horizontal run, 3 m rise: exactly 5 m along the roof.
        let points = vec![[0.,0.,0.], [2.,0.,0.], [2.,4.,3.], [0.,4.,3.]];
        let original = Mesh::from_source(points.clone(), vec![vec![0,1,2],vec![0,2,3]]).unwrap();
        let reversed = Mesh::from_source(points, vec![vec![2,1,0],vec![3,2,0]]).unwrap();
        let merged = original.coalesce_planar_pairs();
        assert_eq!(merged.faces.len(), 1);
        for mesh in [&original, &reversed, &merged] {
            let mut lod = LOD::new(1.);
            mesh.append_mapped_with_roof_uv(&mut lod, "roof_co.paa", false, None, "roof.rvmat", true).unwrap();
            let expected = [(0.,0.), (1.,0.), (1.,-2.5), (0.,-2.5)];
            for face in lod.faces {
                for vertex in face.vertices {
                    let (u,v) = expected[vertex.point_index as usize];
                    assert!((vertex.uv.0-u).abs() < 1e-6);
                    assert!((vertex.uv.1-v).abs() < 1e-6);
                }
            }
        }
        assert_eq!(roof_tile_uv([2.,0.,4.], [0.,1.,0.]).unwrap(), (1.,-2.));
        assert!(roof_tile_uv([2.,0.,4.], [1.,0.,0.]).is_err());
    }

    #[test]
    fn roof_metric_audit_rejects_old_horizontal_projection_and_invalid_uv() {
        let mesh = Mesh::from_source(
            vec![[0.,0.,0.], [2.,0.,0.], [2.,4.,3.], [0.,4.,3.]],
            vec![vec![0,1,2],vec![0,2,3]],
        ).unwrap().coalesce_planar_pairs();
        let mut lod = LOD::new(3.);
        mesh.append_mapped_with_roof_uv(&mut lod, "roof_co.paa", false, None, "roof.rvmat", true).unwrap();
        let mut face = lod.faces.pop().unwrap();
        check_surface_face_uv(&lod, &face).unwrap();
        let saved = face.vertices[0].uv;
        face.vertices[0].uv.0 = f32::NAN;
        assert!(check_surface_face_uv(&lod, &face).is_err());
        face.vertices[0].uv = saved;
        for vertex in &mut face.vertices {
            let (east, _, north) = lod.points[vertex.point_index as usize].coords;
            vertex.uv = (east / 2., -north / 2.);
        }
        assert!(check_surface_face_uv(&lod, &face).is_err());
    }

    #[test]
    fn finish_uv_retains_metres_on_rotated_walls_and_sloped_trim() {
        for (points, expected) in [
            (vec![[0.,0.,0.], [3.,4.,0.], [3.,4.,2.], [0.,0.,2.]],
             [(0.,0.), (2.5,0.), (2.5,-1.), (0.,-1.)]),
            (vec![[0.,0.,0.], [2.,0.,0.], [2.,4.,3.], [0.,4.,3.]],
             [(0.,0.), (1.,0.), (1.,-2.5), (0.,-2.5)]),
        ] {
            for faces in [vec![vec![0,1,2],vec![0,2,3]], vec![vec![2,1,0],vec![3,2,0]]] {
                let mesh = Mesh::from_source(points.clone(), faces).unwrap();
                let merged = mesh.coalesce_planar_pairs();
                for mesh in [&mesh, &merged] {
                    let mut lod = LOD::new(1.);
                    mesh.append_mapped(&mut lod, "house_finish_stone_co.paa", false, None, "stone.rvmat").unwrap();
                    for face in &lod.faces {
                        check_surface_face_uv(&lod, face).unwrap();
                        for vertex in &face.vertices {
                            let (u,v) = expected[vertex.point_index as usize];
                            assert!((vertex.uv.0-u).abs() < 1e-6);
                            assert!((vertex.uv.1-v).abs() < 1e-6);
                        }
                    }
                }
            }
        }
    }

    #[test]
    fn transom_uv_aligns_grain_and_preserves_metric_scale() {
        let points = vec![[0.,0.,0.], [3.,4.,0.], [3.,4.,2.], [0.,0.,2.]];
        let expected = [(0.,0.), (0.,-2.5), (-1.,-2.5), (-1.,0.)];
        for faces in [vec![vec![0,1,2],vec![0,2,3]], vec![vec![2,1,0],vec![3,2,0]]] {
            let mesh = Mesh::from_source(points.clone(), faces).unwrap();
            let merged = mesh.coalesce_planar_pairs();
            for mesh in [&mesh, &merged] {
                let mut lod = LOD::new(1.);
                mesh.append_mapped_with_finish_uv(&mut lod, "house_finish_wood_co.paa", false, None, "wood.rvmat", false, true).unwrap();
                for face in &lod.faces {
                    check_surface_face_uv(&lod, face).unwrap();
                    for vertex in &face.vertices {
                        let (u,v) = expected[vertex.point_index as usize];
                        assert!((vertex.uv.0-u).abs() < 1e-6);
                        assert!((vertex.uv.1-v).abs() < 1e-6);
                    }
                }
            }
        }
        // Horizontal caps retain their original texture frame.
        let cap = Mesh::from_source(vec![[0.,0.,0.],[3.,4.,0.],[1.,4.,0.]], vec![vec![0,1,2]]).unwrap();
        let mut original = LOD::new(1.);
        let mut rotated = LOD::new(1.);
        cap.append_mapped(&mut original, "house_finish_wood_co.paa", false, None, "wood.rvmat").unwrap();
        cap.append_mapped_with_finish_uv(&mut rotated, "house_finish_wood_co.paa", false, None, "wood.rvmat", false, true).unwrap();
        for (a,b) in original.faces[0].vertices.iter().zip(&rotated.faces[0].vertices) {
            assert_eq!(a.uv,b.uv);
        }
    }

    #[test]
    fn finish_uv_near_diagonal_shared_edge_is_not_mirrored() {
        let mesh = Mesh::from_source(
            vec![[4.,2.,0.], [4.,2.,2.], [5.,0.999999,0.], [3.,2.999999,0.]],
            vec![vec![0,1,2],vec![1,0,3]],
        ).unwrap();
        let mut lod = LOD::new(1.);
        mesh.append_mapped(&mut lod, "house_finish_stone_co.paa", false, None, "stone.rvmat").unwrap();
        for (i,j) in [(0,1),(1,0)] {
            let a = lod.faces[0].vertices[i].uv;
            let b = lod.faces[1].vertices[j].uv;
            assert!((a.0-b.0).abs() < 1e-5, "mirrored shared edge: {a:?} {b:?}");
            assert!((a.1-b.1).abs() < 1e-5);
        }
    }

    #[test]
    fn surveyed_upper_wall_wedge_is_convex_and_has_slope() {
        let front=[[0.,0.,20.],[4.,0.,20.],[4.,0.,21.]];
        let slab=extruded_wall_triangle(front,[0.,1.],0.27).unwrap();
        assert_eq!(slab.points.len(),6);
        assert_eq!(slab.faces.len(),8);
        let mut edges=BTreeMap::new();
        for f in &slab.faces {
            for (&a,&b) in f.iter().zip(f.iter().cycle().skip(1)) {
                *edges.entry([a.min(b),a.max(b)]).or_insert(0)+=1;
            }
        }
        assert!(edges.values().all(|&n|n==2));
        assert!(extruded_wall_triangle(front,[1.,0.],0.27).is_err());
    }

    #[test]
    fn far_quad_has_same_boundary_and_never_joins_folded_triangles() {
        let points = vec![[0., 0., 0.], [2., 0., 0.], [2., 2., 0.], [0., 2., 0.]];
        let faces = vec![vec![0, 1, 2], vec![0, 2, 3]];
        let planar = Mesh::from_source(points.clone(), faces.clone()).unwrap();
        let coarse = planar.coalesce_planar_pairs();
        assert_eq!(coarse.faces.len(), 1);
        assert_eq!(
            coarse.faces[0].iter().copied().collect::<BTreeSet<_>>(),
            BTreeSet::from([0, 1, 2, 3])
        );
        assert_eq!(
            planar.normal(&faces[0]).unwrap(),
            coarse.normal(&coarse.faces[0]).unwrap()
        );
        let mut folded = points;
        folded[3][2] = 0.02;
        assert_eq!(
            Mesh::from_source(folded, faces)
                .unwrap()
                .coalesce_planar_pairs()
                .faces
                .len(),
            2
        );
    }

    #[test]
    fn source_quads_reject_invalid_planar_boundary() {
        let face = vec![vec![0, 1, 2, 3]];
        for points in [
            // Bow tie, concave arrow, and a collapsed fourth corner.
            vec![[0.,0.,0.], [2.,2.,0.], [0.,2.,0.], [2.,0.,0.]],
            vec![[0.,0.,0.], [2.,0.,0.], [0.5,0.5,0.], [0.,2.,0.]],
            vec![[0.,0.,0.], [2.,0.,0.], [2.,2.,0.], [2.,1.,0.]],
        ] {
            assert!(Mesh::from_source(points, face.clone()).is_err());
        }
        let square = vec![[0.,0.,0.], [2.,0.,0.], [2.,2.,0.], [0.,2.,0.]];
        for winding in [face, vec![vec![3,2,1,0]]] {
            assert!(Mesh::from_source(square.clone(), winding).is_ok());
        }
    }

    #[test]
    fn concave_and_crossed_collision_prisms_are_rejected() {
        let mut concave = [[0., 0.], [2., 0.], [1., 1.], [2., 2.], [0., 2.]];
        assert!(prism(&concave, [-0.5, 5.]).is_err());
        concave[1..].reverse();
        assert!(prism(&concave, [-0.5, 5.]).is_err());
        let mut crossed = [[0., 2.], [-1., -1.], [2., 1.], [-2., 1.], [1., -1.]];
        assert!(prism(&crossed, [-0.5, 5.]).is_err());
        crossed[1..].reverse();
        assert!(prism(&crossed, [-0.5, 5.]).is_err());
        assert!(prism(&[[0., 0.], [2., 1e-11], [2., 0.]], [-0.5, 5.]).is_err());
    }

    #[test]
    fn collision_counts_must_match_and_lods_cannot_be_empty() {
        let outline = vec![[0., 0.], [2., 0.], [0., 2.]];
        let height = [0., 5.];
        assert!(collision_parts(&[outline.clone(), outline.clone()], &[height]).is_err());
        assert!(collision_parts(&[outline.clone()], &[height, height]).is_err());
        let valid = collision_parts(&[outline], &[height]).unwrap();
        for resolution in [GEOMETRY, VIEW, FIRE] {
            assert!(collision(resolution, &[]).is_err());
            let empty = Mesh::from_source(vec![], vec![]).unwrap();
            assert!(collision(resolution, &[empty]).is_err());
            assert!(collision(resolution, &valid.solids).is_ok());
        }
    }

    #[test]
    fn collision_lods_reject_open_and_inconsistently_wound_shells() {
        for resolution in [GEOMETRY, VIEW, FIRE] {
            let (mut solid, _) = prism(&[[0., 0.], [2., 0.], [0., 2.]], [0., 5.]).unwrap();
            assert!(collision(resolution, std::slice::from_ref(&solid)).is_ok());
            solid.faces[0].reverse();
            assert!(collision(resolution, std::slice::from_ref(&solid)).is_err());
            solid.faces[0].reverse();
            solid.faces.pop();
            assert!(collision(resolution, &[solid]).is_err());
            let triangle = Mesh::from_source(
                vec![[0.,0.,0.], [2.,0.,0.], [0.,2.,0.]], vec![vec![0,1,2]]
            ).unwrap();
            assert!(collision(resolution, &[triangle]).is_err());
        }
    }

    #[test]
    fn collision_lods_reject_concave_and_globally_reversed_shells() {
        for resolution in [GEOMETRY, VIEW, FIRE] {
            let (mut solid, _) = prism(&[[0.,0.], [2.,0.], [2.,2.], [0.,2.]], [0.,2.]).unwrap();
            assert!(collision(resolution, std::slice::from_ref(&solid)).is_ok());
            // Reversing every face preserves the closed edge topology.
            for face in &mut solid.faces { face.reverse(); }
            assert!(collision(resolution, std::slice::from_ref(&solid)).is_err());
            for face in &mut solid.faces { face.reverse(); }

            // Replace the top with a downward-pointing, closed indentation.
            // These are already native E/H/N coordinates.
            solid.points.push([1.,1.,1.]);
            solid.faces.retain(|face| !face.iter().all(|&i| i >= 4));
            solid.faces.extend([vec![4,5,8], vec![5,6,8], vec![6,7,8], vec![7,4,8]]);
            let error = match collision(resolution, &[solid]) {
                Ok(_) => panic!("accepted a concave collision component"),
                Err(error) => error,
            };
            assert!(error.to_string().contains("nonconvex"), "{error}");
        }
    }

    #[test]
    fn collision_lods_reject_zero_volume_and_unreferenced_points() {
        for resolution in [GEOMETRY, VIEW, FIRE] {
            let flat = Mesh::from_source(
                vec![[0.,0.,0.], [2.,0.,0.], [0.,2.,0.]],
                vec![vec![0,1,2], vec![2,1,0]],
            ).unwrap();
            let error = collision(resolution, &[flat]).err().expect("accepted a zero-volume shell");
            assert!(error.to_string().contains("positive volume"), "{error}");

            let (mut solid, _) = prism(&[[0.,0.], [2.,0.], [0.,2.]], [0.,2.]).unwrap();
            assert!(collision(resolution, std::slice::from_ref(&solid)).is_ok());
            // Interior point passes supporting plane checks but is not a
            // vertex of the shell and must not enter the component or Mass tag.
            solid.points.push([0.5, 1., 0.5]);
            let error = collision(resolution, &[solid]).err().expect("accepted an unused point");
            assert!(error.to_string().contains("unreferenced points"), "{error}");
        }
    }

    #[test]
    fn collision_lods_reject_disconnected_coincident_shells() {
        for resolution in [GEOMETRY, VIEW, FIRE] {
            let (mut solid, _) = prism(&[[0.,0.], [2.,0.], [0.,2.]], [0.,2.]).unwrap();
            assert!(collision(resolution, std::slice::from_ref(&solid)).is_ok());
            // A second independent solid at a different location is legal
            // when it is exported as its own named component.
            let (other, _) = prism(&[[4.,0.], [6.,0.], [4.,2.]], [0.,2.]).unwrap();
            assert!(collision(resolution, &[Mesh {
                points: solid.points.clone(), faces: solid.faces.clone(),
            }, other]).is_ok());
            // Duplicate the original shell with independent point indices.
            // Every edge has two opposite incidences and both shells have
            // identical support planes and positive enclosed volume.
            let offset = solid.points.len();
            let extra_points = solid.points.clone();
            let extra_faces: Vec<Vec<usize>> = solid.faces.iter()
                .map(|face| face.iter().map(|&i| i + offset).collect()).collect();
            solid.points.extend(extra_points);
            solid.faces.extend(extra_faces);
            let error = collision(resolution, &[solid]).err().expect("accepted disconnected shells");
            assert!(error.to_string().contains("disconnected shells"), "{error}");
        }
    }

    #[test]
    fn clockwise_convex_prism_permutation_preserves_points_and_faces() {
        let ccw = [[0., 0.], [2., 0.], [2., 2.], [0., 2.]];
        let mut cw = ccw;
        cw[1..].reverse();
        let height = [-0.5, 5.];
        let (expected, reversed) = prism(&ccw, height).unwrap();
        assert!(!reversed);
        let part = collision_parts(&[cw.to_vec()], &[height]).unwrap();
        let ring = &part.changes.reversed_rings[0];
        assert_eq!(ring.source_component_index, 0);
        assert_eq!(ring.source_vertex_indices, [0, 3, 2, 1]);
        assert_eq!(part.solids[0].points, expected.points);
        assert_eq!(part.solids[0].faces, expected.faces);
    }

    #[test]
    fn surveyed_wall_retains_triangles_when_the_merged_normal_is_unstable() {
        let wall = Mesh::from_source(
            vec![
                [5.411, -14.375, 0.],
                [5.423, -14.38, 0.],
                [5.411, -14.375, 25.277],
                [-0.759, -11.805, 25.277],
            ],
            vec![vec![0, 2, 3], vec![2, 0, 1]],
        )
        .unwrap();
        assert!(wall.normal(&[0, 1, 2, 3]).is_err());
        assert!(
            wall.coplanar_quad(&wall.faces[0], &wall.faces[1], 0, 0)
                .is_none()
        );
    }

    #[test]
    fn collapsed_collision_requires_a_solid_covering_both_ends_and_full_height() {
        let solid = vec![[0., 0.], [2., 0.], [0., 2.]];
        let segment = vec![[0., 0.], [0., 0.], [2., 0.]];
        let limits = [[0., 5.], [1., 4.]];
        let parts = collision_parts(&[solid.clone(), segment.clone()], &limits).unwrap();
        assert_eq!(parts.solids.len(), 1);
        assert_eq!(parts.changes.covered_collapses, [[1, 0]]);
        let mut clockwise = solid.clone();
        clockwise[1..].reverse();
        let parts = collision_parts(&[clockwise, segment.clone()], &limits).unwrap();
        assert_eq!(parts.changes.covered_collapses, [[1, 0]]);
        assert_eq!(
            parts.changes.reversed_rings[0].source_vertex_indices,
            [0, 2, 1]
        );
        assert!(collision_parts(&[solid.clone(), segment], &[[0., 5.], [1., 6.]]).is_err());
        let outside = vec![[0., 0.], [0., 0.], [3., 0.]];
        assert!(collision_parts(&[solid, outside], &limits).is_err());
    }

    #[test]
    fn distinct_axis_collinear_corners_require_full_segment_coverage() {
        let upper = [-8.458, 18.5515];
        let middle = [-8.458, 18.5495];
        let lower = [-8.458, 18.5475];
        let neighbor = [-2.856, 26.2285];
        let cover = vec![upper, lower, neighbor];
        let collapsed = vec![upper, middle, lower];
        let limits = [[-0.5, 15.657]; 2];
        assert_eq!(collapsed_triangle(&collapsed), Some([lower, upper]));
        let parts = collision_parts(&[collapsed.clone(), cover], &limits).unwrap();
        assert_eq!(parts.solids.len(), 1);
        assert_eq!(parts.changes.covered_collapses, [[0, 1]]);

        let partial_cover = vec![upper, middle, neighbor];
        assert!(collision_parts(&[collapsed, partial_cover], &limits).is_err());
        assert_eq!(
            collapsed_triangle(&[[3., 1.], [1., 1.], [2., 1.]]),
            Some([[1., 1.], [3., 1.]])
        );
        assert_eq!(
            collapsed_triangle(&[upper, [-8.4579, 18.5495], lower]),
            None
        );

        let concave = vec![[0., 0.], [2., 0.], [1., 1.], [2., 2.], [0., 2.]];
        assert!(collision_parts(&[concave], &[[0., 3.]]).is_err());
    }

    #[test]
    fn diagonal_collinear_corners_require_full_segment_coverage() {
        let start = [4.0155, 14.243];
        let middle = [4.0275, 14.267];
        let end = [4.0285, 14.269];
        let neighbor = [11.8245, 10.18];
        let collapsed = vec![middle, start, end];
        let cover = vec![neighbor, end, start];
        let limits = [[-0.5, 26.264]; 2];
        assert_eq!(collapsed_triangle(&collapsed), Some([start, end]));
        let parts = collision_parts(&[collapsed.clone(), cover], &limits).unwrap();
        assert_eq!(parts.solids.len(), 1);
        assert_eq!(parts.changes.covered_collapses, [[0, 1]]);

        let partial_cover = vec![neighbor, end, middle];
        assert!(collision_parts(&[collapsed, partial_cover], &limits).is_err());
        let next_float = f32::from_bits(middle[1].to_bits() + 1);
        assert_eq!(
            collapsed_triangle(&[start, [middle[0], next_float], end]),
            None
        );
    }
}
