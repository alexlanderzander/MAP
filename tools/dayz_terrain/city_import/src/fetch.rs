use crate::{file_in, read_json, write_json, Bounds, CRS, HEIGHT_DATUM, ORIGIN};
use anyhow::{bail, ensure, Context, Result};
use roxmltree::Document;
use serde::{Deserialize, Serialize};
use serde_json::Value;
use sha2::{Digest, Sha256};
use std::collections::{BTreeMap, BTreeSet, HashSet};
use std::fs::{self, File};
use std::io::{BufReader, Read};
use std::path::{Path, PathBuf};
use std::process::Command;
use std::time::{SystemTime, UNIX_EPOCH};

const ROOT: &str = "https://gdi.berlin.de/";
const LICENSE: &str = "https://www.govdata.de/dl-de/zero-2-0";
const WFS_CRS: &str = "urn:ogc:def:crs:EPSG::25833";

struct Atom {
    name: &'static str,
    endpoint: &'static str,
    tile_width: Option<f64>,
    license: &'static str,
}

const ARCHIVES: &[Atom] = &[
    Atom {
        name: "LoD2",
        endpoint: "a_lod2",
        tile_width: Some(1000.0),
        license: LICENSE,
    },
    Atom {
        name: "DGM1",
        endpoint: "dgm1",
        tile_width: Some(2000.0),
        license: LICENSE,
    },
    Atom {
        name: "bDOM",
        endpoint: "bdom",
        tile_width: Some(2000.0),
        license: LICENSE,
    },
    Atom {
        name: "TrueDOP",
        endpoint: "truedop_2025_sommer",
        tile_width: None,
        license: LICENSE,
    },
];

const FEATURES: &[(&str, &str, &str)] = &[
    ("districts", "alkis", "bezirk"),
    ("buildings", "alkis", "gebaeudeflaechen"),
    ("bridge_areas", "alkis", "bauwerkeflaechen"),
    ("bridge_edges", "alkis", "bauwerkelinien"),
    ("roads", "detailnetz", "c_strassenabschnitte"),
    ("structures", "detailnetz", "b_bauwerke"),
    ("road_carriageways", "strassenbefahrung", "cm_fahrbahn"),
    ("road_sidewalks", "strassenbefahrung", "cl_gehweg"),
    ("road_cycleways", "strassenbefahrung", "ch_radweg"),
    ("water", "gewaesserkarte", "e_gew_gewaesser_fl"),
    ("street_trees", "baumbestand", "strassenbaeume"),
    ("park_trees", "baumbestand", "anlagenbaeume"),
];

pub fn is_source(name: &str) -> bool {
    ARCHIVES.iter().any(|source| source.name == name)
        || FEATURES.iter().any(|source| source.0 == name)
}

#[derive(Deserialize, Serialize)]
pub struct Manifest {
    pub version: u8,
    crs: String,
    height_datum: String,
    origin: [f64; 2],
    pub bounds: Bounds,
    captured_at_epoch: u64,
    pub sources: BTreeMap<String, Source>,
}

#[derive(Deserialize, Serialize)]
pub struct Source {
    pub license: String,
    pub url: String,
    pub catalog: Option<Artifact>,
    pub published: Option<String>,
    pub expected_features: Option<usize>,
    pub artifacts: Vec<Artifact>,
}

#[derive(Clone, Deserialize, Serialize)]
pub struct Artifact {
    pub path: String,
    pub url: String,
    pub sha256: Option<String>,
    pub size: Option<u64>,
    pub feature_count: Option<usize>,
}

pub fn sha(path: &Path) -> Result<String> {
    let mut input = BufReader::new(File::open(path).with_context(|| path.display().to_string())?);
    let mut digest = Sha256::new();
    let mut chunk = [0; 65536];
    loop {
        let length = input.read(&mut chunk)?;
        if length == 0 {
            break;
        }
        digest.update(&chunk[..length]);
    }
    Ok(format!("{:x}", digest.finalize()))
}

fn encode_url(url: &str) -> String {
    let mut encoded = String::new();
    for ch in url.bytes() {
        if ch.is_ascii_alphanumeric() || b"-_.~:/?&=,%".contains(&ch) {
            encoded.push(ch as char);
        } else {
            encoded.push_str(&format!("%{ch:02X}"));
        }
    }
    encoded
}

fn download(path: &Path, url: &str, validate: impl Fn(&Path) -> Result<()>) -> Result<()> {
    if path.exists() {
        validate(path).with_context(|| format!("Invalid cached {}", path.display()))?;
        return Ok(());
    }
    fs::create_dir_all(path.parent().context("Download has no parent")?)?;
    let tmp = path.with_extension(format!("part.{}", std::process::id()));
    let result = (|| {
        let status = Command::new("curl")
            .args([
                "--fail",
                "--silent",
                "--show-error",
                "--location",
                "--proto",
                "=https",
                "--proto-redir",
                "=https",
                "--connect-timeout",
                "15",
                "--max-time",
                "1800",
                "--retry",
                "2",
                "--retry-all-errors",
                "--user-agent",
                "Riffy Berlin geodata importer",
                "--output",
            ])
            .arg(&tmp)
            .arg(encode_url(url))
            .status()
            .context("Running curl")?;
        ensure!(status.success(), "Download failed: {url}");
        validate(&tmp).with_context(|| format!("Checking {url}"))?;
        fs::rename(&tmp, path)?;
        Ok(())
    })();
    if result.is_err() {
        let _ = fs::remove_file(tmp);
    }
    result
}

fn record(root: &Path, path: String, url: String, count: Option<usize>) -> Result<Artifact> {
    let file = file_in(root, &path)?;
    let (sha256, size) = if file.is_file() {
        (Some(sha(&file)?), Some(fs::metadata(&file)?.len()))
    } else {
        (None, None)
    };
    Ok(Artifact {
        path,
        url,
        sha256,
        size,
        feature_count: count,
    })
}

fn parse_tile(name: &str, width: f64) -> Option<Bounds> {
    let (left, north) = name.strip_suffix(".zip")?.rsplit_once('_')?;
    let east = left.rsplit_once('_').map_or(left, |(_, east)| east);
    let east = east.parse::<f64>().ok()? * 1000.0;
    let north = north.parse::<f64>().ok()? * 1000.0;
    Some(Bounds([east, north, east + width, north + width]))
}

fn catalog_text(path: &Path) -> Result<String> {
    let text = fs::read_to_string(path)?;
    let doc = Document::parse(&text)?;
    ensure!(
        doc.root_element()
            .has_tag_name(("http://www.w3.org/2005/Atom", "feed")),
        "Unexpected catalog format"
    );
    Ok(text)
}

fn validate_zip(path: &Path) -> Result<()> {
    let mut magic = [0; 4];
    File::open(path)?.read_exact(&mut magic)?;
    ensure!(&magic == b"PK\x03\x04", "Expected ZIP local header");
    Ok(())
}

fn atom(root: &Path, bounds: Bounds, def: &Atom, fetch: bool) -> Result<Source> {
    let base = format!("{ROOT}data/{}/atom/", def.endpoint);
    let url = format!("{base}0.atom");
    let feed = format!("{}/source.atom", def.name);
    let feed_path = file_in(root, &feed)?;
    download(&feed_path, &url, |path| catalog_text(path).map(drop))?;
    let xml = catalog_text(&feed_path)?;
    let doc = Document::parse(&xml)?;
    let updated = doc
        .root_element()
        .children()
        .find(|node| node.has_tag_name("updated"))
        .and_then(|node| node.text())
        .map(str::to_string);
    let mut names = BTreeMap::new();
    for link in doc.descendants().filter(|node| node.has_tag_name("link")) {
        let Some(href) = link.attribute("href") else {
            continue;
        };
        let Some(name) = href
            .strip_prefix(&base)
            .filter(|name| name.ends_with(".zip"))
        else {
            continue;
        };
        ensure!(
            !name.contains('/') && !name.contains('%') && !name.contains('\\'),
            "Unsafe archive name: {name}"
        );
        if let Some(width) = def.tile_width {
            let tile =
                parse_tile(name, width).with_context(|| format!("Unexpected tile name {name}"))?;
            if !bounds.overlaps(tile) {
                continue;
            }
        }
        names.insert(name, href);
    }
    ensure!(
        !names.is_empty(),
        "No {} files intersect the requested extent",
        def.name
    );
    let download_one = |(name, href): (&str, &str)| -> Result<Artifact> {
        let relative = format!("{}/{name}", def.name);
        if fetch {
            download(&file_in(root, &relative)?, href, validate_zip)?;
        }
        record(root, relative, href.into(), None)
    };
    let mut files = Vec::with_capacity(names.len());
    let entries: Vec<_> = names.into_iter().collect();
    if fetch {
        for (index, group) in entries.chunks(32).enumerate() {
            let stride = group.len().div_ceil(4);
            let batch = std::thread::scope(|scope| {
                let workers: Vec<_> = group
                    .chunks(stride)
                    .map(|part| {
                        scope.spawn(|| {
                            part.iter()
                                .copied()
                                .map(download_one)
                                .collect::<Result<Vec<_>>>()
                        })
                    })
                    .collect();
                workers
                    .into_iter()
                    .map(|worker| worker.join().expect("download worker panicked"))
                    .collect::<Result<Vec<_>>>()
            })?;
            files.extend(batch.into_iter().flatten());
            eprintln!(
                "{}: {}/{} cached (batch {})",
                def.name,
                files.len(),
                entries.len(),
                index + 1
            );
        }
    } else {
        files = entries
            .into_iter()
            .map(download_one)
            .collect::<Result<_>>()?;
    }
    Ok(Source {
        license: def.license.into(),
        url: url.clone(),
        catalog: Some(record(root, feed, url, None)?),
        published: updated,
        expected_features: None,
        artifacts: files,
    })
}

pub fn feature_page(path: &Path) -> Result<Value> {
    let page: Value = read_json(path)?;
    ensure!(
        page["type"] == "FeatureCollection"
            && page["crs"]["properties"]["name"] == WFS_CRS
            && page["features"].is_array(),
        "Unexpected WFS data or output CRS: {}",
        path.display()
    );
    Ok(page)
}

fn wfs(
    root: &Path,
    bounds: Bounds,
    id: &str,
    service: &str,
    layer: &str,
    fetch: bool,
) -> Result<Source> {
    let [w, s, e, n] = bounds.0;
    let base = format!("{ROOT}services/wfs/{service}?service=WFS&version=2.0.0&request=GetFeature&typeNames={service}:{layer}&srsName={CRS}&outputFormat=application/json&bbox={w},{s},{e},{n},{WFS_CRS}");
    let scope = format!("{:x}", Sha256::digest(base.as_bytes()));
    let mut records = Vec::new();
    let mut ids = HashSet::new();
    let mut expected = None;
    let mut published = None;
    if fetch {
        let mut start = 0;
        loop {
            let url = format!("{base}&count=3000&startIndex={start}");
            let relative = format!("{id}/{}/page-{start:07}.json", &scope[..12]);
            let path = file_in(root, &relative)?;
            download(&path, &url, |path| feature_page(path).map(drop))?;
            let page = feature_page(&path)?;
            let total = page["numberMatched"]
                .as_u64()
                .context("WFS did not report a match count")? as usize;
            let features = page["features"].as_array().unwrap();
            if let Some(count) = expected {
                ensure!(
                    count == total,
                    "WFS {id} changed while collecting its pages"
                );
            } else {
                expected = Some(total);
                published = page["timeStamp"].as_str().map(str::to_string);
            }
            ensure!(
                !features.is_empty() || start == total,
                "WFS {id} ended at {start} of {total}"
            );
            for feature in features {
                let identifier = feature["id"].as_str().context("Missing WFS feature ID")?;
                ensure!(
                    ids.insert(identifier.to_string()),
                    "Duplicate WFS feature {identifier} in {id}"
                );
            }
            records.push(record(root, relative, url, Some(features.len()))?);
            start += features.len();
            ensure!(start <= total, "WFS {id} exceeded the reported count");
            if start == total {
                break;
            }
        }
    }
    Ok(Source {
        license: LICENSE.into(),
        url: base,
        catalog: None,
        published,
        expected_features: expected,
        artifacts: records,
    })
}

pub fn collect(root: &Path, bounds: Bounds, selection: &BTreeSet<&str>, fetch: bool) -> Result<()> {
    fs::create_dir_all(root)?;
    let chosen = |name| selection.is_empty() || selection.contains(name);
    let key_payload = serde_json::to_vec(&(bounds, selection))?;
    let key = format!("{:x}", Sha256::digest(&key_payload));
    let manifest = root.join(format!(
        "{}-{}.json",
        if fetch { "sources" } else { "inventory" },
        &key[..12]
    ));
    let tmp = manifest.with_extension(format!("part.{}", std::process::id()));
    let mut sources = BTreeMap::new();
    for def in ARCHIVES.iter().filter(|source| chosen(source.name)) {
        let data = atom(root, bounds, def, fetch)?;
        eprintln!("{}: {} source archives", def.name, data.artifacts.len());
        sources.insert(def.name.to_string(), data);
    }
    for &(id, service, layer) in FEATURES.iter().filter(|source| chosen(source.0)) {
        let data = wfs(root, bounds, id, service, layer, fetch)?;
        if let Some(count) = data.expected_features {
            eprintln!("{id}: {count} features");
        }
        sources.insert(id.to_string(), data);
    }
    let data = Manifest {
        version: 1,
        crs: CRS.into(),
        height_datum: HEIGHT_DATUM.into(),
        origin: ORIGIN,
        bounds,
        captured_at_epoch: SystemTime::now().duration_since(UNIX_EPOCH)?.as_secs(),
        sources,
    };
    write_json(&tmp, &data)?;
    fs::rename(&tmp, &manifest)?;
    println!("{}", manifest.display());
    Ok(())
}

impl Manifest {
    pub fn load(path: &Path) -> Result<(Self, PathBuf)> {
        let data: Self = read_json(path)?;
        ensure!(
            data.version == 1
                && data.crs == CRS
                && data.height_datum == HEIGHT_DATUM
                && data.origin == ORIGIN,
            "Source manifest has the wrong Berlin coordinate frame or version"
        );
        data.bounds.validate()?;
        Ok((
            data,
            path.parent()
                .context("Source manifest has no parent")?
                .to_owned(),
        ))
    }

    pub fn verify_selected(
        &self,
        cache: &Path,
        names: impl IntoIterator<Item = impl AsRef<str>>,
    ) -> Result<()> {
        for name in names {
            let name = name.as_ref();
            let data = self
                .sources
                .get(name)
                .with_context(|| format!("Missing source {name}"))?;
            ensure!(
                !data.artifacts.is_empty(),
                "{name} inventory has no downloaded assets"
            );
            if let Some(expected) = data.expected_features {
                ensure!(
                    data.artifacts
                        .iter()
                        .map(|item| item.feature_count.unwrap_or(0))
                        .sum::<usize>()
                        == expected,
                    "Incomplete {name} feature collection"
                );
            }
            for item in data.catalog.iter().chain(&data.artifacts) {
                let file = file_in(cache, &item.path)?;
                let Some(expected) = &item.sha256 else {
                    bail!("Missing asset {}", item.path)
                };
                ensure!(
                    sha(&file)? == *expected && Some(fs::metadata(&file)?.len()) == item.size,
                    "Checksum or size changed for {}",
                    item.path
                );
            }
        }
        Ok(())
    }

    pub fn verify(&self, cache: &Path) -> Result<()> {
        self.verify_selected(cache, self.sources.keys())
    }
}

pub fn verify(path: &Path) -> Result<()> {
    let (data, cache) = Manifest::load(path)?;
    data.verify(&cache)?;
    println!(
        "Verified {} source sets in {}",
        data.sources.len(),
        path.display()
    );
    Ok(())
}
