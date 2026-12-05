//! Post-process exact city MLOD sources: add a foundation skirt under every wall and inner faces.
//!
//! berlin-city-mlod-shell SOURCES_JSON OUT_ROOT
//!   SOURCES_JSON: {"sources": {"riffy/berlinfull/models/city/<tile>/<name>.p3d": "/path/to/source.p3d", ...}}
//!   Writes OUT_ROOT/<tile>/<name>.p3d. Visual (resolution 1) gets skirt + inner faces; resolution 3 gets the skirt.
//!   Collision, roadway and all other LODs are copied unchanged.

use anyhow::{Context, Result, ensure};
use dayzmake_core::p3d::{Face, LOD, P3D, Point, Vertex};
use std::{collections::BTreeMap, fs::File, io::{BufReader, BufWriter}, path::Path};

const SKIRT: f32 = 2.5;

fn normal(lod: &LOD, face: &Face) -> (f32, f32, f32) {
    lod.face_normals[face.vertices[0].normal_index as usize]
}

fn add_skirt(lod: &mut LOD) {
    let mut new_points: Vec<Point> = Vec::new();
    let mut new_faces: Vec<Face> = Vec::new();
    let base = lod.points.len() as u32;
    let mut lowered: BTreeMap<u32, u32> = BTreeMap::new();
    for face in &lod.faces {
        let (_, ny, _) = normal(lod, face);
        if ny.abs() > 0.5 || face.vertices.len() < 3 {
            continue; // roofs and floors
        }
        let ys: Vec<f32> = face.vertices.iter().map(|v| lod.points[v.point_index as usize].coords.1).collect();
        let (lo, hi) = ys.iter().fold((f32::MAX, f32::MIN), |(a, b), &y| (a.min(y), b.max(y)));
        if hi - lo < 1.0 {
            continue;
        }
        let n = face.vertices.len();
        for i in 0..n {
            let (a, b) = (&face.vertices[i], &face.vertices[(i + 1) % n]);
            if (ys[i] - lo).abs() > 0.02 || (ys[(i + 1) % n] - lo).abs() > 0.02 {
                continue; // only the bottom edge of the wall
            }
            let mut lower = |src: u32, pts: &mut Vec<Point>| -> u32 {
                *lowered.entry(src).or_insert_with(|| {
                    let mut p = Point::new();
                    let c = lod.points[src as usize].coords;
                    p.coords = (c.0, c.1 - SKIRT, c.2);
                    p.flags = lod.points[src as usize].flags;
                    pts.push(p);
                    base + pts.len() as u32 - 1
                })
            };
            let a_low = lower(a.point_index, &mut new_points);
            let b_low = lower(b.point_index, &mut new_points);
            // continue the wall's winding downwards: (b, a, a', b')
            let mut quad = Face::new();
            quad.flags = face.flags;
            quad.texture = face.texture.clone();
            quad.material = face.material.clone();
            for (pi, src) in [(b.point_index, b), (a.point_index, a), (a_low, a), (b_low, b)] {
                let mut v = Vertex::new();
                v.point_index = pi;
                v.normal_index = src.normal_index;
                v.uv = src.uv;
                quad.vertices.push(v);
            }
            new_faces.push(quad);
        }
    }
    lod.points.extend(new_points);
    lod.faces.extend(new_faces);
}

fn add_inner_faces(lod: &mut LOD) -> bool {
    if lod.faces.len() * 2 > u16::MAX as usize {
        return false;
    }
    let mut inner = Vec::with_capacity(lod.faces.len());
    let mut normals = Vec::with_capacity(lod.faces.len());
    let first = lod.face_normals.len();
    for face in &lod.faces {
        let (x, y, z) = normal(lod, face);
        let index = (first + normals.len()) as u32;
        normals.push((-x, -y, -z));
        let mut back = Face::new();
        back.flags = face.flags;
        back.texture = face.texture.clone();
        back.material = face.material.clone();
        for v in face.vertices.iter().rev() {
            let mut w = Vertex::new();
            w.point_index = v.point_index;
            w.normal_index = index;
            w.uv = v.uv;
            back.vertices.push(w);
        }
        inner.push(back);
    }
    lod.face_normals.extend(normals);
    lod.faces.extend(inner);
    true
}

fn process(src: &Path, dst: &Path) -> Result<(usize, bool)> {
    let mut p3d = P3D::read(&mut BufReader::new(File::open(src)?)).with_context(|| format!("read {}", src.display()))?;
    let mut skirts = 0;
    let mut inner_ok = true;
    for lod in &mut p3d.lods {
        if lod.resolution == 1.0 || lod.resolution == 3.0 {
            let (pts0, faces0) = (lod.points.len(), lod.faces.len());
            add_skirt(lod);
            let (pts1, faces1) = (lod.points.len(), lod.faces.len());
            skirts += faces1 - faces0;
            let inner = lod.resolution == 1.0 && add_inner_faces(lod);
            if lod.resolution == 1.0 {
                inner_ok = inner;
            }
            // Keep named selections and UV sets consistent with the new points and faces.
            let appended: Vec<Vec<(f32, f32)>> = lod.faces[faces0..]
                .iter()
                .map(|f| f.vertices.iter().map(|v| v.uv).collect())
                .collect();
            for tagg in &mut lod.taggs {
                if tagg.active != 0 && tagg.is_selection() && tagg.data.len() == pts0 + faces0 {
                    let (pts, faces) = tagg.data.split_at(pts0);
                    let mut data = pts.to_vec();
                    data.resize(pts1, 0);
                    data.extend_from_slice(faces);
                    data.resize(pts1 + faces1, 0);
                    if inner {
                        data.extend_from_slice(faces); // inner face follows its outer face's selection (doors)
                        data.resize(pts1 + 2 * faces1, 0);
                    }
                    tagg.data = data;
                } else if tagg.name == "#UVSet#" {
                    for uvs in &appended {
                        for (u, v) in uvs {
                            tagg.data.extend_from_slice(&u.to_le_bytes());
                            tagg.data.extend_from_slice(&v.to_le_bytes());
                        }
                    }
                }
            }
            ensure!(lod.points.len() <= u16::MAX as usize && lod.faces.len() <= u16::MAX as usize,
                    "{}: LOD exceeds native capacity", src.display());
        }
    }
    std::fs::create_dir_all(dst.parent().unwrap())?;
    p3d.write(&mut BufWriter::new(File::create(dst)?))?;
    Ok((skirts, inner_ok))
}

fn main() -> Result<()> {
    let args: Vec<String> = std::env::args().collect();
    ensure!(args.len() == 3, "usage: berlin-city-mlod-shell SOURCES_JSON OUT_ROOT");
    let data: serde_json::Value = serde_json::from_reader(File::open(&args[1])?)?;
    let sources = data["sources"].as_object().context("missing sources")?;
    let out = Path::new(&args[2]);
    let (mut done, mut skirt_faces, mut no_inner) = (0usize, 0usize, 0usize);
    for (path, src) in sources {
        let rel = path.strip_prefix("riffy/berlinfull/models/city/").context("unexpected model path")?;
        let (s, inner) = process(Path::new(src.as_str().unwrap()), &out.join(rel))?;
        done += 1;
        skirt_faces += s;
        no_inner += usize::from(!inner);
    }
    println!("{done} models: {skirt_faces} skirt faces added, {no_inner} too large for inner faces");
    Ok(())
}
