//! Compare authored collision and walkable surfaces with the compiled city models.
use anyhow::{bail, ensure, Context, Result};
use dayzmake_core::{
    odol::Odol,
    p3d::{LOD, P3D},
};
use forest_core::odol;
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::{
    collections::BTreeMap,
    fs,
    io::{self, BufWriter, Cursor, Write},
    path::PathBuf,
};

const GEOMETRY: f32 = 1e13;
const ROADWAY: f32 = 3e15;
const VIEW: f32 = 6e15;
const FIRE: f32 = 7e15;
const PHYSICS: [f32; 4] = [GEOMETRY, ROADWAY, VIEW, FIRE];
const CONCRETE: &str = r"dz\surfaces\data\roadway\concrete_ext.paa";
type Point = [u32; 3];
type Face = Vec<Point>;

fn point(xyz: [f32; 3]) -> Result<Point> {
    ensure!(
        xyz.iter().all(|v| v.is_finite() && v.abs() < 8192.),
        "Invalid local point"
    );
    // Both formats retain f32 positions. Normalize signed zero without rounding
    // together distinct points or aligning a displaced model.
    Ok(xyz.map(|v| if v == 0. { 0 } else { v.to_bits() }))
}

#[derive(Default, Debug, PartialEq, Eq)]
struct Component {
    points: Vec<Point>,
    faces: Vec<Face>,
}

struct Surface {
    points: Vec<Point>,
    faces: Vec<Vec<usize>>,
}

impl Surface {
    fn directed_faces(&self, native: bool) -> Result<Vec<Face>> {
        self.faces
            .iter()
            .map(|face| {
                ensure!((3..=4).contains(&face.len()), "Invalid face arity");
                let mut corners = face
                    .iter()
                    .map(|&point| {
                        self.points
                            .get(point)
                            .copied()
                            .context("Bad face point index")
                    })
                    .collect::<Result<Vec<_>>>()?;
                for (i, p) in corners.iter().enumerate() {
                    ensure!(!corners[..i].contains(p), "Face repeats the same point");
                }
                // ODOL stores the opposite directed corner order from the editable MLOD.
                // Cyclic rotations are equivalent. An isolated reversal is an error.
                if native {
                    corners.reverse();
                }
                let first = (0..corners.len())
                    .min_by_key(|&index| corners[index])
                    .context("Empty face")?;
                corners.rotate_left(first);
                Ok(corners)
            })
            .collect()
    }

    fn components<'a>(
        &self,
        faces: &[Face],
        groups: impl IntoIterator<Item = (&'a str, Vec<usize>)>,
    ) -> Result<BTreeMap<&'a str, Component>> {
        let mut owners = vec![None; self.points.len()];
        let mut components = BTreeMap::new();
        for (name, selection) in groups {
            ensure!(!selection.is_empty(), "Empty collision component {name}");
            let mut component = Component::default();
            for index in selection {
                let owner = owners
                    .get_mut(index)
                    .with_context(|| format!("Bad point index in component {name}"))?;
                ensure!(
                    owner.replace(name).is_none(),
                    "Point assigned to multiple collision components at {name}"
                );
                component.points.push(self.points[index]);
            }
            component.points.sort_unstable();
            ensure!(
                components.insert(name, component).is_none(),
                "Repeated collision component {name}"
            );
        }
        for (indices, face) in self.faces.iter().zip(faces) {
            let owner = owners[indices[0]].context("Face has no collision component")?;
            ensure!(
                indices.iter().all(|&index| owners[index] == Some(owner)),
                "Face crosses collision components at {owner}"
            );
            components
                .get_mut(owner)
                .context("Missing collision component")?
                .faces
                .push(face.clone());
        }
        for (name, component) in &mut components {
            ensure!(!component.faces.is_empty(), "No collision faces in {name}");
            component.faces.sort_unstable();
        }
        Ok(components)
    }
}

fn component_name(name: &str) -> bool {
    name.strip_prefix("component")
        .is_some_and(|id| !id.is_empty() && id.bytes().all(|byte| byte.is_ascii_digit()))
}

fn source_groups(authored: &LOD) -> Result<Vec<(&str, Vec<usize>)>> {
    let points = authored.points.len();
    authored
        .taggs
        .iter()
        .filter(|tag| component_name(&tag.name))
        .map(|tag| {
            ensure!(
                tag.active == 1 && tag.data.len() == points + authored.faces.len(),
                "Malformed source collision component {}",
                tag.name
            );
            let (membership, faces) = tag.data.split_at(points);
            for (face, &selected) in authored.faces.iter().zip(faces) {
                let expected = face
                    .vertices
                    .iter()
                    .all(|v| membership.get(v.point_index as usize) == Some(&1));
                ensure!(
                    expected == (selected == 1),
                    "Source component {} has inconsistent point and face membership",
                    tag.name
                );
            }
            let selected = membership
                .iter()
                .enumerate()
                .filter_map(|(index, &weight)| (weight == 1).then_some(index))
                .collect();
            Ok((tag.name.as_str(), selected))
        })
        .collect()
}

fn same_directed_faces(mut expected: Vec<Face>, mut actual: Vec<Face>) -> Result<()> {
    expected.sort_unstable();
    actual.sort_unstable();
    ensure!(
        expected == actual,
        "Directed surfaces differ after normalizing ODOL winding ({} authored / {} native faces)",
        expected.len(),
        actual.len()
    );
    Ok(())
}

fn verify_lod(authored: &LOD, compiled: &odol::Lod) -> Result<(usize, usize)> {
    let source = Surface {
        points: authored
            .points
            .iter()
            .map(|p| {
                let (x, y, z) = p.coords;
                point([x, y, z])
            })
            .collect::<Result<_>>()?,
        faces: authored
            .faces
            .iter()
            .map(|face| {
                face.vertices
                    .iter()
                    .map(|v| v.point_index as usize)
                    .collect()
            })
            .collect(),
    };
    let native = Surface {
        points: compiled
            .vertices
            .iter()
            .copied()
            .map(point)
            .collect::<Result<_>>()?,
        faces: compiled
            .faces
            .iter()
            .map(|face| face.iter().copied().map(usize::from).collect())
            .collect(),
    };
    let before = source.directed_faces(false)?;
    let after = native.directed_faces(true)?;
    ensure!(!before.is_empty(), "Empty authored physics LOD");
    let face_count = before.len();
    if authored.resolution == ROADWAY {
        ensure!(
            compiled.face_textures.len() == after.len()
                && compiled.face_textures.iter().all(|&id| compiled
                    .textures
                    .get(usize::from(id))
                    .is_some_and(|path| path.eq_ignore_ascii_case(CONCRETE))),
            "Compiled Roadway lost its concrete surface"
        );
        same_directed_faces(before, after)?;
        return Ok((face_count, 0));
    }

    let expected = source.components(&before, source_groups(authored)?)?;
    let native_groups = compiled
        .selections
        .iter()
        .filter(|(name, _)| component_name(name))
        .map(|(name, indices)| {
            (
                name.as_str(),
                indices.iter().copied().map(usize::from).collect(),
            )
        });
    let actual = native.components(&after, native_groups)?;
    ensure!(
        expected.len() == actual.len(),
        "Collision component count differs ({} authored / {} native)",
        expected.len(),
        actual.len()
    );
    for (name, authored) in &expected {
        let compiled = actual
            .get(name)
            .with_context(|| format!("Missing native collision component {name}"))?;
        ensure!(
            authored == compiled,
            "Collision component {name} differs in points or directed faces"
        );
    }
    Ok((face_count, expected.len()))
}

fn verify(source: &P3D, bytes: &[u8]) -> Result<Vec<Value>> {
    let metadata = Odol::read(&mut Cursor::new(bytes))?;
    ensure!(
        metadata.version == 56
            && metadata.property_class == "house"
            && (metadata.mass - 1000.).abs() < 0.1,
        "Expected an ODOL v56 house with verified collision mass"
    );
    let native = odol::read(bytes, |_, r| PHYSICS.contains(&r))?;
    ensure!(
        native.len() == PHYSICS.len()
            && source
                .lods
                .iter()
                .filter(|lod| PHYSICS.contains(&lod.resolution))
                .count()
                == PHYSICS.len(),
        "Expected all four authored and compiled physics LODs"
    );
    let mut report = Vec::new();
    for resolution in PHYSICS {
        let authored = source
            .lods
            .iter()
            .find(|lod| lod.resolution == resolution)
            .with_context(|| format!("Missing authored LOD {resolution}"))?;
        let compiled = native
            .iter()
            .find(|lod| lod.resolution == resolution)
            .with_context(|| format!("Missing compiled {}", authored.name()))?;
        if resolution != ROADWAY {
            let properties = &metadata
                .lods
                .iter()
                .find(|lod| lod.resolution == resolution)
                .with_context(|| format!("Missing compiled metadata for {}", authored.name()))?
                .properties;
            ensure!(
                properties
                    .iter()
                    .any(|(key, value)| key == "autocenter" && value == "0"),
                "{} lost its authored fixed model origin",
                authored.name()
            );
        }
        let (faces, components) =
            verify_lod(authored, compiled).with_context(|| authored.name())?;
        report.push(json!({"resolution": authored.name(), "faces": faces, "collisionComponents": components}));
    }
    Ok(report)
}

fn main() -> Result<()> {
    let paths = std::env::args_os()
        .skip(1)
        .map(PathBuf::from)
        .collect::<Vec<_>>();
    let [export, output] = paths.as_slice() else {
        bail!("Usage: verify_city_odol EXPORT_MANIFEST.json BINARIZE_OUTPUT_DIRECTORY");
    };
    let rows: Value = serde_json::from_slice(&fs::read(export)?)?;
    ensure!(
        rows["format"] == "berlin-city-direct-mlod-1",
        "Unexpected city export format"
    );
    let root = export
        .parent()
        .context("City export directory is missing")?;
    let models = rows["buildings"]
        .as_array()
        .context("City manifest has no models")?;
    ensure!(!models.is_empty(), "City manifest is empty");
    let mut log = BufWriter::new(io::stdout().lock());
    for row in models {
        let name = row["name"].as_str().context("Missing model name")?;
        ensure!(
            name.starts_with("berlin_")
                && name
                    .bytes()
                    .all(|b| { b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'_' }),
            "Invalid city model name"
        );
        let source_file = root.join("models").join(format!("{name}.p3d"));
        let source = fs::read(&source_file)?;
        let source_sha = format!("{:x}", Sha256::digest(&source));
        ensure!(
            row["sha256"] == source_sha,
            "Source model diverges from its manifest: {name}"
        );
        let source = P3D::read(&mut Cursor::new(source))?;
        let compiled = fs::read(output.join(format!("{name}.p3d")))?;
        let lods = verify(&source, &compiled).with_context(|| format!("Verifying {name}"))?;
        serde_json::to_writer(
            &mut log,
            &json!({
                "model": name,
                "mlodSha256": source_sha,
                "odolSha256": format!("{:x}", Sha256::digest(&compiled)),
                "verification": "city_odol_exact_physics_v1",
                "physicsLods": lods,
            }),
        )?;
        writeln!(log)?;
    }
    log.flush()?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn surface(points: &[[f32; 3]], faces: &[&[usize]]) -> Surface {
        Surface {
            points: points.iter().map(|&xyz| point(xyz).unwrap()).collect(),
            faces: faces.iter().map(|indices| indices.to_vec()).collect(),
        }
    }

    #[test]
    fn odol_winding_and_reindexing_match_but_wrong_winding_fails() {
        let a = [0., 0., 0.];
        let b = [0., 1., 0.];
        let c = [1., 0., 0.];
        let authored = surface(&[a, b, c], &[&[0, 1, 2]]);
        let native = surface(&[c, b, a], &[&[1, 2, 0]]);
        let before = authored.directed_faces(false).unwrap();
        same_directed_faces(before.clone(), native.directed_faces(true).unwrap()).unwrap();

        assert!(same_directed_faces(before, native.directed_faces(false).unwrap()).is_err());
    }

    #[test]
    fn keeps_submillimetre_changes_but_normalizes_signed_zero() {
        assert_eq!(point([0., 0., -0.]).unwrap(), point([-0., 0., 0.]).unwrap());
        let b = [0., 1., 0.];
        let c = [1., 0., 0.];
        let authored = surface(&[[1., 1., 0.], b, c], &[&[0, 1, 2]]);
        let native = surface(&[[1., 1., 0.0001], b, c], &[&[2, 1, 0]]);
        assert!(same_directed_faces(
            authored.directed_faces(false).unwrap(),
            native.directed_faces(true).unwrap(),
        )
        .is_err());
    }

    #[test]
    fn groups_must_own_whole_faces_and_keep_duplicate_coordinates_separate() {
        let points = [
            [0., 0., 0.],
            [1., 0., 0.],
            [0., 1., 0.],
            [0., 0., 0.],
            [1., 0., 0.],
            [0., 0., 1.],
        ];
        let geometry = surface(&points, &[&[0, 1, 2], &[3, 4, 5]]);
        let faces = geometry.directed_faces(false).unwrap();
        let valid = geometry
            .components(
                &faces,
                [
                    ("component01", vec![0, 1, 2]),
                    ("component02", vec![3, 4, 5]),
                ],
            )
            .unwrap();
        assert_eq!(valid["component01"].faces, faces[..1]);
        assert_eq!(valid["component02"].faces, faces[1..]);

        let invalid = geometry.components(
            &faces,
            [
                ("component01", vec![0, 1, 5]),
                ("component02", vec![3, 4, 2]),
            ],
        );
        assert!(invalid
            .unwrap_err()
            .to_string()
            .contains("crosses collision components"));
    }
}
