//! Pack a single generated building and check the actual PBO entries after reopening it.
use anyhow::{Context, Result, ensure};
use dayzmake_core::{
    config::{Config, ConfigClass, ConfigEntry, is_rapified},
    odol::Odol,
    p3d::P3D,
    pbo::{PBO, PackOptions},
    paa::Paa,
    warning::Warnings,
};
use serde_json::json;
use sha2::{Digest, Sha256};
use std::{collections::{BTreeMap, BTreeSet}, env, fs, io::Cursor, path::Path};

// Virtual DayZ paths can differ in slash direction, case and leading root
// separator between source and Binarize output. Compare the same namespace.
fn canonical_path(path: &str) -> String {
    path.replace('/', "\\").trim_start_matches('\\').to_ascii_lowercase()
}

fn digest(bytes: &[u8]) -> String {
    format!("{:x}", Sha256::digest(bytes))
}

// PackOptions::build rapifies textual RVMATs, unlike PAA files. Check the
// exact expected serialized material, not the unrelated text-file digest.
fn verify_material_bytes(source: &[u8], packed: &[u8]) -> Result<()> {
    if is_rapified(source) {
        ensure!(source == packed, "pre-rapified material changed");
    } else {
        let config = Config::read(&mut Cursor::new(source), None, &[], &mut Warnings::new())?;
        let mut expected = Vec::new();
        config.write_rapified(&mut expected)?;
        ensure!(expected == packed, "packed RVMAT differs from rapified source");
    }
    Ok(())
}

// A valid archive checksum and seven LODs do not prove that the exact
// animated source (or official compiler output) survived packaging.
fn verify_model_bytes(source: &[u8], packed: &[u8], format: &str) -> Result<String> {
    ensure!(source.get(..4) == Some(format.as_bytes()), "expected {format} in staged model");
    ensure!(packed.get(..4) == Some(format.as_bytes()), "expected {format} in packed model");
    ensure!(source == packed, "packed P3D differs from staged model");
    Ok(digest(packed))
}

// model.cfg can remain editable text; if the packer rapifies it, require
// the exact serialization of the staged configuration instead.
fn verify_skeleton_config(source: &[u8], packed: &[u8]) -> Result<()> {
    if source == packed {
        return Ok(());
    }
    verify_material_bytes(source, packed).context("packed model.cfg differs from staged skeleton")
}

fn source_asset(folder: &Path, relative: &str) -> Result<Vec<u8>> {
    let path = relative.split('\\').fold(folder.to_path_buf(), |p, part| p.join(part));
    fs::read(&path).with_context(|| format!("Missing staged asset {}", path.display()))
}

fn lod_signature(lods: &[f32]) -> Result<Vec<String>> {
    ensure!(lods.iter().all(|v| v.is_finite() && *v >= 0.0), "invalid LOD resolution");
    let mut bits = lods.iter().map(|v| v.to_bits()).collect::<Vec<_>>();
    bits.sort_unstable();
    ensure!(bits.windows(2).all(|pair| pair[0] != pair[1]), "duplicate LOD resolution");
    for resolution in [1e13f32, 1e15, 3e15, 6e15, 7e15] {
        ensure!(bits.contains(&resolution.to_bits()), "missing collision, roadway or memory LOD {resolution}");
    }
    ensure!(lods.iter().any(|v| *v < 1000.0), "missing visual Resolution LOD");
    Ok(bits.iter().map(|v| format!("{v:08x}")).collect())
}

// The surveyed pilot explicitly exports Resolution 1 and 3. Generic LOD
// validity alone permits a different distance or an extra visual LOD.
fn building_lod_signature(house_name: &str, lods: &[f32]) -> Result<Vec<String>> {
    let signature = lod_signature(lods)?;
    if house_name.eq_ignore_ascii_case("Land_berlin_debe01yyk00006af_exterior") {
        let expected = lod_signature(&[1., 3., 1e13, 1e15, 3e15, 6e15, 7e15])?;
        ensure!(signature == expected, "Sophienstrasse 5 requires exact Resolution 1/3 and five special LODs");
    }
    Ok(signature)
}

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
    let prefix = canonical_path(archive.prefix().context("PBO prefix missing")?);
    let config = archive.file_data("config.bin")?.context("missing config.bin")?;
    let surveyed_pilot = house_name.eq_ignore_ascii_case("Land_berlin_debe01yyk00006af_exterior");
    let mut source_config_sha256 = BTreeMap::new();
    let mut packed_config_sha256 = BTreeMap::new();
    if surveyed_pilot {
        let staged = source_asset(folder, "config.cpp")?;
        verify_material_bytes(&staged, &config).context("packed config.bin differs from staged vehicle config")?;
        source_config_sha256.insert("config.cpp".to_owned(), digest(&staged));
        packed_config_sha256.insert("config.bin".to_owned(), digest(&config));
    }
    let cfg = Config::read_rapified(&mut Cursor::new(config))?;
    let house = class(class(cfg.root(), "CfgVehicles")?, house_name)?;
    ensure!(house.parent() == Some("HouseNoDestruct"), "unexpected house base");
    let door = class(class(house, "Doors")?, "door1")?;
    ensure!(matches!(door.get("component"), Some(ConfigEntry::StringEntry(name)) if name == "door1"), "door action missing");
    let Some(ConfigEntry::StringEntry(path)) = house.get("model") else { anyhow::bail!("missing model path") };
    let path = canonical_path(path);
    let prefix_slash = format!("{prefix}\\");
    let relative = path.strip_prefix(&prefix_slash).context("model path outside addon prefix")?;
    let model_data = archive.file_data(relative)?.context("missing packed house")?;
    let staged_model = source_asset(folder, relative)?;
    let model_sha256 = verify_model_bytes(&staged_model, &model_data, format)?;
    let source_model_sha256 = digest(&staged_model);
    drop(staged_model);
    let mut textures: BTreeSet<String>;
    let materials: BTreeSet<String>;
    let lods: Vec<f32>;
    if format == "MLOD" {
        let model = P3D::read(&mut model_data.as_slice())?;
        let model_cfg = format!("{}\\model.cfg", relative.rsplit_once('\\').context("missing tile")?.0);
        let packed = archive.file_data(&model_cfg)?.context("editable skeleton config missing")?;
        if surveyed_pilot {
            let staged = source_asset(folder, &model_cfg)?;
            verify_skeleton_config(&staged, &packed)?;
            source_config_sha256.insert(model_cfg.clone(), digest(&staged));
            packed_config_sha256.insert(model_cfg, digest(&packed));
        }
        textures = model.textures().keys().map(|p| canonical_path(p)).collect();
        materials = model.materials().keys().filter(|p| !p.is_empty()).map(|p| canonical_path(p)).collect();
        lods = model.lods.iter().map(|l| l.resolution).collect();
    } else {
        if surveyed_pilot {
            let model_cfg = format!("{}\\\\model.cfg", relative.rsplit_once('\\\\').context("missing tile")?.0);
            ensure!(archive.file_data(&model_cfg)?.is_none(), "ODOL archive contains editable skeleton config");
        }
        let model = Odol::read(&mut Cursor::new(model_data))?;
        ensure!(model.bone_count > 0 && model.animations.iter().any(|a| a.source.eq_ignore_ascii_case("door1") && a.kind <= 3), "compiled door animation missing");
        textures = model.lods.iter().flat_map(|l| l.textures.iter().map(|p| canonical_path(p))).collect();
        materials = model.lods.iter().flat_map(|l| l.materials.iter().filter(|m| !m.name.is_empty())
            .map(|m| canonical_path(&m.name))).collect();
        textures.extend(model.lods.iter().flat_map(|l| l.materials.iter()).flat_map(|m| m.textures.iter())
            .map(|path| canonical_path(path)));
        lods = model.lods.iter().map(|l| l.resolution).collect();
    }
    let lod_resolution_bits = building_lod_signature(house_name, &lods)?;
    let mut packed_asset_sha256 = BTreeMap::new();
    let mut source_asset_sha256 = BTreeMap::new();
    let mut staged_normals = Vec::new();
    let mut staged_specular = Vec::new();
    for material in &materials {
        let relative = material.trim_start_matches('\\').strip_prefix(&prefix_slash)
            .context("Unresolved external face material")?;
        let mat = archive.file_data(relative)?.with_context(|| format!("Missing packed material {relative}"))?;
        let staged = source_asset(folder, relative)?;
        verify_material_bytes(&staged, &mat).with_context(|| format!("Material {relative}"))?;
        source_asset_sha256.insert(relative.to_owned(), digest(&staged));
        packed_asset_sha256.insert(relative.to_owned(), digest(&mat));
        let material_config = Config::read(&mut Cursor::new(mat), None, &[], &mut Warnings::new())?;
        let stage = class(material_config.root(), "Stage1")?;
        let Some(ConfigEntry::StringEntry(texture)) = stage.get("texture") else {
            anyhow::bail!("Material {relative} has no normal map");
        };
        ensure!(texture.to_lowercase().ends_with("_nohq.paa"), "Expected NOHQ normal map");
        let normal = canonical_path(texture);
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
                let specular_path = canonical_path(texture);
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
        let staged = source_asset(folder, entry)?;
        ensure!(staged == bytes, "packed PAA differs from staged source {entry}");
        source_asset_sha256.insert(entry.to_owned(), digest(&staged));
        packed_asset_sha256.insert(entry.to_owned(), digest(&bytes));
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
    let pbo_sha256 = digest(&encoded);
    fs::write(output, encoded)?;
    ensure!(digest(&fs::read(output)?) == pbo_sha256, "written PBO differs from validated bytes");
    println!("{}", serde_json::to_string_pretty(&json!({
        "format": format, "bytes": fs::metadata(output)?.len(), "prefix": prefix, "class": house_name,
        "model_entry": relative, "texture_entries": custom, "materials": materials, "normal_maps": staged_normals, "specular_maps": staged_specular, "lod_count": lods.len(), "pbo_checksum_validated": true,
        "lod_resolution_bits": lod_resolution_bits, "model_sha256": model_sha256,
        "source_model_sha256": source_model_sha256,
        "pbo_sha256": pbo_sha256, "packed_asset_sha256": packed_asset_sha256,
        "source_asset_sha256": source_asset_sha256,
        "source_config_sha256": source_config_sha256, "packed_config_sha256": packed_config_sha256
    }))?);
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn canonicalizes_dayz_virtual_paths() {
        assert_eq!(canonical_path(r"\Riffy/BerlinFull/Models/City/TILE.PAA"),
                   r"riffy\berlinfull\models\city\tile.paa");
        assert_eq!(canonical_path(r"dz\surfaces\data\roadway\concrete_ext.paa"),
                   r"dz\surfaces\data\roadway\concrete_ext.paa");
    }

    #[test]
    fn verifies_unique_lod_types_not_only_count() {
        let baseline = vec![1., 3., 1e13, 1e15, 3e15, 6e15, 7e15];
        let mut reordered = baseline.clone();
        reordered.reverse();
        assert_eq!(lod_signature(&baseline).unwrap(), lod_signature(&reordered).unwrap());
        let mut duplicate = baseline.clone();
        duplicate[1] = 1.;
        assert!(lod_signature(&duplicate).is_err());
        let mut wrong = baseline.clone();
        wrong[6] = 9e15;
        assert!(lod_signature(&wrong).is_err());
        let mut invalid = baseline.clone();
        invalid[0] = f32::NAN;
        assert!(lod_signature(&invalid).is_err());
        let mut changed = baseline.clone();
        changed[1] = 4.;
        assert_ne!(lod_signature(&baseline).unwrap(), lod_signature(&changed).unwrap());
    }

    #[test]
    fn surveyed_pilot_requires_exact_visual_lod_resolutions() {
        let house = "Land_berlin_debe01yyk00006af_exterior";
        let baseline = vec![1., 3., 1e13, 1e15, 3e15, 6e15, 7e15];
        let expected = building_lod_signature(house, &baseline).unwrap();
        let mut reordered = baseline.clone();
        reordered.reverse();
        assert_eq!(building_lod_signature(house, &reordered).unwrap(), expected);

        let mut shifted = baseline.clone();
        shifted[1] = 4.;
        assert!(lod_signature(&shifted).is_ok());
        assert!(building_lod_signature(house, &shifted).is_err());
        assert!(building_lod_signature("OtherHouse", &shifted).is_ok());

        let mut missing = baseline.clone();
        missing.remove(1);
        assert!(building_lod_signature(house, &missing).is_err());
        let mut extra = baseline;
        extra.push(5.);
        assert!(building_lod_signature(house, &extra).is_err());
    }

    #[test]
    fn textual_material_must_match_exact_rapification() {
        let src = b"class Stage1 { texture = \"example_nohq.paa\"; };";
        let config = Config::read(&mut Cursor::new(src), None, &[], &mut Warnings::new()).unwrap();
        let mut packed = Vec::new();
        config.write_rapified(&mut packed).unwrap();
        assert_ne!(digest(src), digest(&packed));
        assert!(verify_material_bytes(src, &packed).is_ok());
        assert!(verify_material_bytes(&packed, &packed).is_ok());
        let changed = b"class Stage1 { texture = \"wrong_nohq.paa\"; };";
        assert!(verify_material_bytes(changed, &packed).is_err());
        let mut damaged = packed.clone();
        damaged[0] ^= 1;
        assert!(verify_material_bytes(src, &damaged).is_err());
        assert!(verify_material_bytes(&packed, &damaged).is_err());
    }

    #[test]
    fn model_payload_must_match_staged_bytes_and_requested_format() {
        for (format, source) in [("MLOD", b"MLOD-test".as_slice()), ("ODOL", b"ODOL-test".as_slice())] {
            assert_eq!(verify_model_bytes(source, source, format).unwrap(), digest(source));
            let mut changed = source.to_vec();
            changed[5] ^= 1;
            assert!(verify_model_bytes(source, &changed, format).is_err());
            assert!(verify_model_bytes(&changed, source, format).is_err());
            assert!(verify_model_bytes(source, &source[..4], format).is_err());
            assert!(verify_model_bytes(source, source, if format == "MLOD" { "ODOL" } else { "MLOD" }).is_err());
            assert!(verify_model_bytes(b"", source, format).is_err());
        }
    }

    #[test]
    fn skeleton_config_must_match_text_or_exact_rapification() {
        let source = b"class CfgModels { class House { skeletonName = \"House_Skeleton\"; }; };";
        let cfg = Config::read(&mut Cursor::new(source), None, &[], &mut Warnings::new()).unwrap();
        let mut packed = Vec::new();
        cfg.write_rapified(&mut packed).unwrap();
        assert!(verify_skeleton_config(source, source).is_ok());
        assert!(verify_skeleton_config(source, &packed).is_ok());
        let changed = b"class CfgModels { class House { skeletonName = \"Other_Skeleton\"; }; };";
        assert!(verify_skeleton_config(source, changed).is_err());
        assert!(verify_skeleton_config(changed, &packed).is_err());
        packed[0] ^= 1;
        assert!(verify_skeleton_config(source, &packed).is_err());
    }

    #[test]
    fn packed_bytes_have_stable_sha256() {
        assert_eq!(digest(b"abc"), "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad");
        assert_ne!(digest(b"abc"), digest(b"abd"));
    }
}
