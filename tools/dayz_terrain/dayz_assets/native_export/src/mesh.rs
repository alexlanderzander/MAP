use anyhow::{Context, Result, ensure};
use dayzmake_core::p3d::{Face, LOD, Point, Tagg, Vertex};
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

fn dot(a: [f64; 3], b: [f64; 3]) -> f64 {
    a.into_iter().zip(b).map(|(x, y)| x * y).sum()
}

fn key(p: Position) -> Key {
    p.map(|x| if x == 0. { 0 } else { x.to_bits() })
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
        Ok(unit)
    }

    pub fn append(&self, lod: &mut LOD, texture: &str, upward_native: bool) -> Result<()> {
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
            for &index in indices {
                let mut vertex = Vertex::new();
                vertex.normal_index = normal_index;
                vertex.point_index = offset + index as u32;
                face.vertices.push(vertex);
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
        (same_direction && plane && positive_corners).then_some(quad)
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

pub fn prism(outline: &[[f32; 2]], [bottom, top]: [f32; 2]) -> Result<Mesh> {
    let count = outline.len();
    ensure!(
        (3..=64).contains(&count) && bottom.is_finite() && top.is_finite() && top > bottom,
        "Collision needs a nonempty convex prism"
    );
    for (i, &a) in outline.iter().enumerate() {
        let b = outline[(i + 1) % count];
        let c = outline[(i + 2) % count];
        let [ax, ay] = a.map(f64::from);
        let [bx, by] = b.map(f64::from);
        let [cx, cy] = c.map(f64::from);
        ensure!(
            (bx - ax) * (cy - by) - (by - ay) * (cx - bx) > 1e-10,
            "Collision outline is nonconvex or wound backwards"
        );
        ensure!(
            outline.iter().all(|other| {
                let [x, y] = other.map(f64::from);
                (bx - ax) * (y - ay) - (by - ay) * (x - ax) >= -1e-10
            }),
            "Collision outline crosses a supporting edge"
        );
    }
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
    Mesh::from_source(points, faces)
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
    let mut lod = LOD::new(resolution);
    for mesh in components {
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
    fn concave_and_crossed_collision_prisms_are_rejected() {
        let concave = [[0., 0.], [2., 0.], [1., 1.], [2., 2.], [0., 2.]];
        assert!(prism(&concave, [-0.5, 5.]).is_err());
        let crossed = [[0., 2.], [-1., -1.], [2., 1.], [-2., 1.], [1., -1.]];
        assert!(prism(&crossed, [-0.5, 5.]).is_err());
        let solid = prism(&[[0., 0.], [2., 0.], [0., 2.]], [-0.5, 5.]).unwrap();
        assert_eq!(solid.points.len(), 6);
        assert_eq!(solid.faces.len(), 8);
    }
}
