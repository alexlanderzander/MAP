use crate::{als, fetch, file_in, read_json, write_json, Bounds};
use anyhow::{ensure, Context, Result};
use serde_json::{json, Value};
use std::collections::BTreeSet;
use std::fs;
use std::path::Path;
use std::process::Command;

fn member_cell(member: &str) -> Option<([f64; 2], &str)> {
    let stem = member.rsplit('/').next()?.strip_suffix(".las")?;
    let coordinates = stem.strip_prefix("3dm_33_")?.strip_suffix("_1_be")?;
    let (east, north) = coordinates.split_once('_')?;
    if east.len() != 3 || north.len() != 4 {
        return None;
    }
    Some((
        [
            f64::from(east.parse::<u16>().ok()?) * 1000.,
            f64::from(north.parse::<u16>().ok()?) * 1000.,
        ],
        stem,
    ))
}

fn verify_tile(path: &Path) -> Result<()> {
    let proof: Value = read_json(&path.join("proof.json"))?;
    ensure!(
        proof["format"] == "riffy-berlin-als-tile-1",
        "Invalid ALS tile receipt"
    );
    for file in ["heights.f32le", "heights.vrt"] {
        ensure!(
            proof["output_sha256"][file] == fetch::sha(&path.join(file))?,
            "ALS cache contents changed at {}",
            path.display()
        );
    }
    Ok(())
}

pub(crate) fn export(
    manifest_path: &Path,
    cache: &Path,
    report: &Path,
    bounds: Bounds,
) -> Result<()> {
    let manifest: fetch::Manifest = read_json(manifest_path)?;
    let root = manifest_path
        .parent()
        .context("ALS manifest needs a parent")?;
    let source = manifest
        .sources
        .get("ALS")
        .context("Manifest has no ALS source")?;
    ensure!(
        source.url == "https://gdi.berlin.de/data/a_als/atom/0.atom",
        "Expected Berlin ALS catalogue"
    );
    let mut missing_archives = Vec::new();
    let mut tiles = Vec::new();
    let mut included_cells = BTreeSet::new();
    for item in &source.artifacts {
        let archive = file_in(root, &item.path)?;
        let Some((size, digest)) = item.size.zip(item.sha256.as_deref()) else {
            missing_archives.push(&item.path);
            continue;
        };
        ensure!(
            digest.len() == 64 && digest.bytes().all(|b| b.is_ascii_hexdigit()),
            "Invalid ALS archive digest"
        );
        ensure!(
            archive.metadata()?.len() == size,
            "ALS archive size changed: {}",
            archive.display()
        );
        let revision = cache.join(digest);
        fs::create_dir_all(&revision)?;
        let verified = revision.join("verified-archive.json");
        let stamp = json!({"path": archive.canonicalize()?, "bytes": size,
            "modified": archive.metadata()?.modified()?.duration_since(std::time::UNIX_EPOCH)?.as_nanos().to_string(),
            "sha256": digest});
        if verified.is_file() {
            ensure!(
                read_json::<Value>(&verified)? == stamp,
                "ALS archive identity changed: {}",
                archive.display()
            );
        } else {
            ensure!(
                fetch::sha(&archive)? == digest,
                "ALS archive checksum changed: {}",
                archive.display()
            );
            write_json(&verified, &stamp)?;
        }
        let listing = Command::new("unzip")
            .args(["-Z", "-1"])
            .arg(archive.canonicalize()?)
            .output()?;
        ensure!(
            listing.status.success(),
            "Could not list {}",
            archive.display()
        );
        for member in std::str::from_utf8(&listing.stdout)?.lines() {
            let Some(([east, north], stem)) = member_cell(member) else {
                continue;
            };
            if !bounds.overlaps(Bounds([east, north, east + 1000., north + 1000.])) {
                continue;
            }
            ensure!(
                included_cells.insert(stem.to_owned()),
                "Duplicate ALS cell {stem}"
            );
            let output = revision.join("tile-1").join(stem);
            let cache_hit = output.is_dir();
            if cache_hit {
                verify_tile(&output)?;
            } else {
                fs::create_dir_all(output.parent().unwrap())?;
                als::run_zip(&archive, member, &output)
                    .with_context(|| format!("{}: {member}", archive.display()))?;
            }
            tiles.push(json!({"member": member, "archiveSha256": digest, "output": output, "cacheHit": cache_hit}));
        }
    }
    write_json(
        report,
        &json!({"format": "riffy-berlin-als-batch-1", "sourceManifestSha256": fetch::sha(manifest_path)?,
        "boundsUtm": bounds, "tiles": tiles, "archivesWithoutVerifiedDownload": missing_archives}),
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn indexes_survey_members_by_their_utm_cell() {
        assert_eq!(
            member_cell("sub/3dm_33_389_5818_1_be.las"),
            Some(([389000., 5818000.], "3dm_33_389_5818_1_be"))
        );
        assert_eq!(member_cell("3dm_32_389_5818_1_be.las"), None);
        assert_eq!(member_cell("3dm_33_389_5818_1_be.laz"), None);
    }
}
