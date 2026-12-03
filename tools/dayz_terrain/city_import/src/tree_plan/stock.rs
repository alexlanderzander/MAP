use super::Point;
use crate::{
    trees::{LEAFY, NEEDLED},
    world::float,
    WORLD_SIZE,
};
use anyhow::{bail, ensure, Context, Result};
use std::collections::HashMap;
use std::fs::File;
use std::io::Read;
use std::path::Path;

const TERRAIN_BUILDER_EAST: f64 = 200_000.0;
const BASIS_EPSILON: f64 = 0.000002;

#[derive(Clone, Copy, PartialEq, Eq, Hash, Debug)]
enum Species {
    Birch,
    Pine,
}

impl Species {
    fn template(template: &str) -> Result<Self> {
        match template.to_ascii_lowercase().as_str() {
            "t_betulapendula_2f" => Ok(Self::Birch),
            "t_pinussylvestris_2f" => Ok(Self::Pine),
            _ => bail!("Unknown generated stock tree template {template}"),
        }
    }

    fn model(path: &str) -> Option<Self> {
        let matches = |model: &str| {
            path.len() == model.len()
                && path
                    .bytes()
                    .zip(model.bytes())
                    .all(|(a, b)| a.eq_ignore_ascii_case(&b) || (a == b'\\' && b == b'/'))
        };
        if matches(LEAFY) {
            Some(Self::Birch)
        } else if matches(NEEDLED) {
            Some(Self::Pine)
        } else {
            None
        }
    }
}

#[derive(Clone, Copy, PartialEq, Eq, Hash, Debug)]
pub(super) struct Key(Species, u32, u32);

struct Transform {
    cos: f64,
    sin: f64,
    scale: f64,
}

impl Transform {
    fn basis(&self) -> [f64; 9] {
        [
            self.cos, 0.0, -self.sin, 0.0, self.scale, 0.0, self.sin, 0.0, self.cos,
        ]
    }
}

pub(super) struct Catalog(HashMap<Key, Transform>);

impl Catalog {
    pub(super) fn read(path: &Path) -> Result<Self> {
        Self::from_rows(File::open(path).with_context(|| path.display().to_string())?)
    }

    fn from_rows(input: impl Read) -> Result<Self> {
        let mut rows = csv::ReaderBuilder::new()
            .delimiter(b';')
            .has_headers(false)
            .from_reader(input);
        let mut result = HashMap::new();
        for row in rows.records() {
            let row = row?;
            ensure!(row.len() == 8, "Expected eight Terrain Builder tree fields");
            let species = Species::template(&row[0])?;
            let x = row[1].parse::<f64>()? - TERRAIN_BUILDER_EAST;
            let z = row[2].parse::<f64>()?;
            let yaw = row[3].parse::<f64>()?;
            let pitch = row[4].parse::<f64>()?;
            let roll = row[5].parse::<f64>()?;
            let scale = row[6].parse::<f64>()?;
            ensure!(
                (0.0..WORLD_SIZE).contains(&x)
                    && (0.0..WORLD_SIZE).contains(&z)
                    && (0.0..=360.0).contains(&yaw)
                    && pitch == 0.0
                    && roll == 0.0
                    && (0.01..=10.0).contains(&scale),
                "Unexpected generated stock tree position or transform"
            );
            let (sin, cos) = yaw.to_radians().sin_cos();
            let transform = Transform {
                cos: cos * scale,
                sin: sin * scale,
                scale,
            };
            let key = Key(species, (x as f32).to_bits(), (z as f32).to_bits());
            ensure!(
                result.insert(key, transform).is_none(),
                "Repeated stock tree coordinate"
            );
        }
        ensure!(!result.is_empty(), "Stock tree list is empty");
        Ok(Self(result))
    }

    pub(super) fn count(&self) -> usize {
        self.0.len()
    }

    pub(super) fn identify(&self, path: &str, raw: &[u8]) -> Result<Option<(Key, Point)>> {
        let Some(species) = Species::model(path) else {
            return Ok(None);
        };
        let x = float(raw, 36)?;
        let z = float(raw, 44)?;
        let key = Key(species, x.to_bits(), z.to_bits());
        let Some(transform) = self.0.get(&key) else {
            return Ok(None);
        };
        for (index, expected) in transform.basis().into_iter().enumerate() {
            let difference = (f64::from(float(raw, index * 4)?) - expected).abs();
            if !difference.is_finite() || difference > BASIS_EPSILON {
                return Ok(None);
            }
        }
        // The corrected WRP stores the same X/Z and basis, with Y recalculated
        // onto native terrain. Height is deliberately excluded from this match.
        Ok(Some((key, [f64::from(x), f64::from(z)])))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn cannot_remove_an_authored_tree_based_on_its_model_and_point_only() {
        let csv = b"\"t_BetulaPendula_2f\";200042.000;15616.000;90.000;0;0;1.0;33.042\n";
        let catalog = Catalog::from_rows(&csv[..]).unwrap();
        let raw = |angle: f32, elevation: f32| {
            let (sin, cos) = angle.to_radians().sin_cos();
            [
                cos, 0.0, -sin, 0.0, 1.0, 0.0, sin, 0.0, cos, 42.0, elevation, 15616.0,
            ]
            .into_iter()
            .flat_map(f32::to_le_bytes)
            .collect::<Vec<_>>()
        };
        assert!(catalog.identify(LEAFY, &raw(90.0, 35.0)).unwrap().is_some());
        assert!(catalog
            .identify(LEAFY, &raw(31.0, 33.042))
            .unwrap()
            .is_none());
        assert!(catalog
            .identify(NEEDLED, &raw(90.0, 35.0))
            .unwrap()
            .is_none());
    }
}
