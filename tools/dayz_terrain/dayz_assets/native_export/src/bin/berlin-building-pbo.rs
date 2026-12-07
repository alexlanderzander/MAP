//! Pack a single generated building and check the actual PBO entries after reopening it.
use anyhow::{Context, Result, ensure};
use dayzmake_core::{
    config::{Config, ConfigClass, ConfigEntry},
    odol::Odol,
    p3d::P3D,
    pbo::{PBO, PackOptions},
    paa::Paa,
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
    let mut textures: BTreeSet<String>;
    let materials: BTreeSet<String>;
    let lods: Vec<f32>;
    if format == "MLOD" {
        let model = P3D::read(&mut model_data.as_slice())?;
        let model_cfg = format!("{}\\model.cfg", relative.rsplit_once('\\').context("missing tile")?.0);
        ensure!(archive.file_data(&model_cfg)?.is_some(), "editable skeleton config missing");
        textures = model.textures().keys().map(|p| p.to_lowercase()).collect();
        materials = model.materials().keys().filter(|p| !p.is_empty()).map(|p| p.to_lowercase()).collect();
        lods = model.lods.iter().map(|l| l.resolution).collect();
    } else {
        let model = Odol::read(&mut Cursor::new(model_data))?;
        ensure!(model.bone_count > 0 && model.animations.iter().any(|a| a.source.eq_ignore_ascii_case("door1") && a.kind <= 3), "compiled door animation missing");
        textures = model.lods.iter().flat_map(|l| l.textures.iter().map(|p| p.to_lowercase())).collect();
        materials = model.lods.iter().flat_map(|l| l.materials.iter().filter(|m| !m.name.is_empty())
            .map(|m| m.name.to_lowercase())).collect();
        textures.extend(model.lods.iter().flat_map(|l| l.materials.iter()).flat_map(|m| m.textures.iter())
            .map(|path| path.to_lowercase()));
        lods = model.lods.iter().map(|l| l.resolution).collect();
    }
    for resolution in [1e13f32, 1e15, 3e15, 6e15, 7e15] {
        ensure!(lods.contains(&resolution), "missing collision, roadway or memory LOD {resolution}");
    }
    let mut staged_normals = Vec::new();
    let mut staged_specular = Vec::new();
    for material in &materials {
        let relative = material.trim_start_matches('\\').strip_prefix(&prefix_slash)
            .context("Unresolved external face material")?;
        let mat = archive.file_data(relative)?.with_context(|| format!("Missing packed material {relative}"))?;
        let material_config = Config::read(&mut Cursor::new(mat), None, &[], &mut Warnings::new())?;
        let stage = class(material_config.root(), "Stage1")?;
        let Some(ConfigEntry::StringEntry(texture)) = stage.get("texture") else {
            anyhow::bail!("Material {relative} has no normal map");
        };
        ensure!(texture.to_lowercase().ends_with("_nohq.paa"), "Expected NOHQ normal map");
        let normal = texture.to_lowercase();
        if format == "ODOL" {
            ensure!(textures.contains(&normal), "Compiled material lost its normal map");
        }
        textures.insert(normal.clone());
        staged_normals.push(normal);
        // DayZ Super Stage5 accepts either a procedural constant or an
        // actual SMDI texture. For the latter, verify the dependency and
        // demand that native compilation preserves the material stage.
        if let Some(ConfigEntry::ClassEntry(specular)) = material_config.root().get("Stage5") {
            if let Some(ConfigEntry::StringEntry(texture)) = specular.get("texture") {
                let specular_path = texture.to_lowercase();
                if specular_path.ends_with("_smdi.paa") {
                    ensure!(specular_path.trim_start_matches('\\').starts_with(&prefix_slash),
                            "Unresolved external SMDI map");
                    if format == "ODOL" {
                        ensure!(textures.contains(&specular_path), "Compiled material lost its SMDI map");
                    }
                    textures.insert(specular_path.clone());
                    staged_specular.push(specular_path);
                }
            }
        }
    }
    let expected_normal = format!("{}_nohq.paa", relative.trim_end_matches(".p3d"));
    if archive.file_data(&expected_normal)?.is_some() {
        ensure!(staged_normals.iter().any(|p| p == &format!("{prefix_slash}{expected_normal}")),
                "Normal texture was packaged but is absent from the model's material stages");
    }
    let mut custom = Vec::new();
    for texture in textures.iter().filter(|t| t.ends_with(".paa")) {
        let normalized = texture.trim_start_matches('\\');
        if normalized.starts_with("dz\\") { continue; } // Vanilla roadway surface.
        let entry = normalized.strip_prefix(&prefix_slash).context("texture outside declared dependencies")?;
        let bytes = archive.file_data(entry)?.with_context(|| format!("missing texture {entry}"))?;
        let paa = Paa::read(&mut Cursor::new(bytes))?;
        ensure!(paa.width() >= 4 && paa.mipmap_count() >= 2, "Incomplete PAA {entry}");
        if entry.ends_with("_nohq.paa") {
            ensure!(paa.compression() == "DXT5" && paa.tagg("GGATZIWS") == Some(&[5,4,2,3]),
                    "Invalid NOHQ block format or channel layout");
        }
        if entry.ends_with("_smdi.paa") {
            ensure!(paa.compression() == "DXT1", "Expected BC1 SMDI map");
        }
        custom.push(entry);
    }
    ensure!(!custom.is_empty(), "house does not use a packed facade texture");
    fs::write(output, encoded)?;
    println!("{}", serde_json::to_string_pretty(&json!({
        "format": format, "bytes": fs::metadata(output)?.len(), "prefix": prefix, "class": house_name,
        "model_entry": relative, "texture_entries": custom, "materials": materials, "normal_maps": staged_normals, "specular_maps": staged_specular, "lod_count": lods.len(), "pbo_checksum_validated": true
    }))?);
    Ok(())
}
