//! Pack a single generated building and check the actual PBO entries after reopening it.
use anyhow::{Context, Result, ensure};
use dayzmake_core::{
    config::{Config, ConfigClass, ConfigEntry},
    odol::Odol,
    p3d::P3D,
    pbo::{PBO, PackOptions},
    warning::Warnings,
};
use serde_json::json;
use std::{collections::BTreeSet, env, fs, io::Cursor, path::Path};

fn class<'a>(parent: &'a ConfigClass, name: &str) -> Result<&'a ConfigClass> {
    match parent.get(name) {
        Some(ConfigEntry::ClassEntry(entry)) => Ok(entry),
        _ => anyhow::bail!("Missing config class {name}"),
    }
}

fn main() -> Result<()> {
    let args = env::args().skip(1).collect::<Vec<_>>();
    ensure!(args.len() == 4, "usage: berlin-building-pbo ADDON OUT.pbo HOUSE_CLASS MLOD|ODOL");
    let (folder, output, house_name, format) = (Path::new(&args[0]), Path::new(&args[1]), &args[2], args[3].as_str());
    ensure!(matches!(format, "MLOD" | "ODOL"), "Unsupported model format");
    let mut options = PackOptions::build();
    if format == "ODOL" {
        // The compiler baked these animations into the native P3D.
        options.exclude.push("**/model.cfg".into());
    }
    let mut warnings = Warnings::new();
    let pbo = PBO::from_directory(folder, &options, None, &mut warnings)?;
    fs::create_dir_all(output.parent().context("missing output directory")?)?;
    let mut encoded = Vec::new();
    pbo.write(&mut encoded)?;
    let archive = PBO::read(&mut encoded.as_slice())?;
    ensure!(archive.checksum().is_some() && archive.checksum() == archive.computed_checksum(), "PBO checksum mismatch");
    let prefix = archive.prefix().context("PBO prefix missing")?.replace('/', "\\").to_lowercase();
    let config = archive.file_data("config.bin")?.context("missing config.bin")?;
    let cfg = Config::read_rapified(&mut Cursor::new(config))?;
    let house = class(class(cfg.root(), "CfgVehicles")?, house_name)?;
    ensure!(house.parent() == Some("HouseNoDestruct"), "unexpected house base");
    let door = class(class(house, "Doors")?, "door1")?;
    ensure!(matches!(door.get("component"), Some(ConfigEntry::StringEntry(name)) if name == "door1"), "door action missing");
    let Some(ConfigEntry::StringEntry(path)) = house.get("model") else { anyhow::bail!("missing model path") };
    let path = path.trim_start_matches('\\').to_lowercase();
    let prefix_slash = format!("{prefix}\\");
    let relative = path.strip_prefix(&prefix_slash).context("model path outside addon prefix")?;
    let model_data = archive.file_data(relative)?.context("missing packed house")?;
    ensure!(model_data.get(..4) == Some(format.as_bytes()), "expected {format} in packed model");
    let textures: BTreeSet<String>;
    let lods: Vec<f32>;
    if format == "MLOD" {
        let model = P3D::read(&mut model_data.as_slice())?;
        let model_cfg = format!("{}\\model.cfg", relative.rsplit_once('\\').context("missing tile")?.0);
        ensure!(archive.file_data(&model_cfg)?.is_some(), "editable skeleton config missing");
        textures = model.textures().keys().map(|p| p.to_lowercase()).collect();
        lods = model.lods.iter().map(|l| l.resolution).collect();
    } else {
        let model = Odol::read(&mut Cursor::new(model_data))?;
        ensure!(model.bone_count > 0 && model.animations.iter().any(|a| a.source.eq_ignore_ascii_case("door1") && a.kind <= 3), "compiled door animation missing");
        textures = model.lods.iter().flat_map(|l| l.textures.iter().map(|p| p.to_lowercase())).collect();
        lods = model.lods.iter().map(|l| l.resolution).collect();
    }
    for resolution in [1e13f32, 1e15, 3e15, 6e15, 7e15] {
        ensure!(lods.contains(&resolution), "missing collision, roadway or memory LOD {resolution}");
    }
    let mut custom = Vec::new();
    for texture in textures.iter().filter(|t| t.ends_with(".paa")) {
        let normalized = texture.trim_start_matches('\\');
        if normalized.starts_with("dz\\") { continue; } // Vanilla roadway surface.
        let entry = normalized.strip_prefix(&prefix_slash).context("texture outside declared dependencies")?;
        let bytes = archive.file_data(entry)?.with_context(|| format!("missing texture {entry}"))?;
        ensure!(bytes.len() > 128, "empty PAA {entry}");
        custom.push(entry);
    }
    ensure!(!custom.is_empty(), "house does not use a packed facade texture");
    fs::write(output, encoded)?;
    println!("{}", serde_json::to_string_pretty(&json!({
        "format": format, "bytes": fs::metadata(output)?.len(), "prefix": prefix, "class": house_name,
        "model_entry": relative, "texture_entries": custom, "lod_count": lods.len(), "pbo_checksum_validated": true
    }))?);
    Ok(())
}
