use crate::{file_in, read_json, write_json, Bounds, CRS, HEIGHT_DATUM, ORIGIN};
use anyhow::{anyhow, bail, ensure, Context, Result};
use roxmltree::Document;
use serde::{Deserialize, Serialize};
use serde_json::Value;
use sha2::{Digest, Sha256};
use std::collections::{BTreeMap, BTreeSet, HashSet};
use std::ffi::OsStr;
use std::fs::{self, File, OpenOptions};
use std::io::{BufReader, Read, Seek, SeekFrom};
use std::path::{Path, PathBuf};
use std::process::Command;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::time::{SystemTime, UNIX_EPOCH};

const ROOT: &str = "https://gdi.berlin.de/";
const LICENSE: &str = "https://www.govdata.de/dl-de/zero-2-0";
const WFS_CRS: &str = "urn:ogc:def:crs:EPSG::25833";

struct Atom {
    name: &'static str,
    endpoint: &'static str,
    tile_width: Option<f64>,
    license: &'static str,
    regions: &'static [&'static str],
}

const ARCHIVES: &[Atom] = &[
    Atom {
        name: "LoD2",
        endpoint: "a_lod2",
        tile_width: Some(1000.0),
        license: LICENSE,
        regions: &[],
    },
    Atom {
        name: "DGM1",
        endpoint: "dgm1",
        tile_width: Some(2000.0),
        license: LICENSE,
        regions: &[],
    },
    Atom {
        name: "bDOM",
        endpoint: "bdom",
        tile_width: Some(2000.0),
        license: LICENSE,
        regions: &[],
    },
    Atom {
        name: "TrueDOP",
        endpoint: "truedop_2025_sommer",
        tile_width: None,
        license: LICENSE,
        regions: &[],
    },
];

const REGIONAL_ARCHIVES: &[Atom] = &[
    Atom {
        name: "TrueDOP2026",
        endpoint: "truedop_2026",
        tile_width: None,
        license: LICENSE,
        regions: &[
            "Mitte", "Nord", "Nordost", "Nordwest", "Ost", "Süd", "Südost", "Südwest", "West",
        ],
    },
    Atom {
        name: "ALS",
        endpoint: "a_als",
        tile_width: None,
        license: LICENSE,
        regions: &[
            "Mitte", "Nord", "Nordost", "Nordwest", "Ost", "Sued", "Suedost", "Suedwest", "West",
        ],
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

const ADDITIONAL_FEATURES: &[(&str, &str, &str)] = &[
    ("road_curbs", "strassenbefahrung", "bd_bordstein"),
    (
        "road_tram_tracks",
        "strassenbefahrung",
        "bz_gleiskoerper_strab",
    ),
    (
        "road_clearances",
        "strassenbefahrung",
        "al_durchfahrtshoehe",
    ),
    (
        "urban_structure_2024",
        "ua_stadtstruktur",
        "b_stadtstruktur_differenziert_2024",
    ),
    (
        "building_age",
        "ua_gebaeudealter",
        "ua_gebaeudealter_baualter",
    ),
    ("building_heights", "ua_gebaeudehoehen", "gebaeudehoehen"),
    (
        "water_depth_lines",
        "morphologie_gewaesser",
        "morphologie_gewaesser_li",
    ),
    (
        "water_depth_areas",
        "morphologie_gewaesser",
        "morphologie_gewaesser_pol",
    ),
    ("water_bank_structure", "ua_gewaesserstrukturguete", "seen"),
];

pub fn is_source(name: &str) -> bool {
    ARCHIVES
        .iter()
        .chain(REGIONAL_ARCHIVES)
        .any(|source| source.name == name)
        || FEATURES
            .iter()
            .chain(ADDITIONAL_FEATURES)
            .any(|source| source.0 == name)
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

fn curl() -> Command {
    let mut command = Command::new("curl");
    command.args([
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
        "--user-agent",
        "Riffy Berlin geodata importer",
    ]);
    command
}

fn download(path: &Path, url: &str, validate: impl Fn(&Path) -> Result<()>) -> Result<()> {
    if path.exists() {
        validate(path).with_context(|| format!("Invalid cached {}", path.display()))?;
        return Ok(());
    }
    fs::create_dir_all(path.parent().context("Download has no parent")?)?;
    let tmp = path.with_extension(format!("part.{}", std::process::id()));
    let result = (|| {
        let status = curl()
            .args([
                "--max-time",
                "1800",
                "--retry",
                "2",
                "--retry-all-errors",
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

fn validate_regional_zip(path: &Path) -> Result<()> {
    validate_zip(path)?;
    let mut file = File::open(path)?;
    // The end-of-central-directory record (also present in ZIP64) is at most
    // 22 bytes plus a 65535-byte archive comment from the end of the file.
    let count = file.metadata()?.len().min(22 + u64::from(u16::MAX)) as usize;
    let mut tail = vec![0; count];
    file.seek(SeekFrom::End(-(count as i64)))?;
    file.read_exact(&mut tail)?;
    ensure!(
        tail.windows(22).enumerate().any(|(i, entry)| {
            &entry[..4] == b"PK\x05\x06"
                && i + 22 + usize::from(u16::from_le_bytes([entry[20], entry[21]])) == count
        }),
        "ZIP is missing its end-of-central-directory record"
    );
    Ok(())
}

#[derive(Deserialize, PartialEq, Serialize)]
struct RemoteArchive {
    url: String,
    length: u64,
    etag: String,
}

fn archive_headers(url: &str, response: &str) -> Result<RemoteArchive> {
    let final_response = response
        .rsplit("\r\n\r\n")
        .find(|response| response.starts_with("HTTP/"))
        .context("No final HTTP headers")?;
    let mut headers = final_response.lines();
    ensure!(
        headers
            .next()
            .and_then(|line| line.split_whitespace().nth(1))
            == Some("200"),
        "HEAD did not return HTTP 200"
    );
    let fields: BTreeMap<_, _> = headers
        .filter_map(|line| line.split_once(':'))
        .map(|(key, value)| (key.to_ascii_lowercase(), value.trim()))
        .collect();
    let length = fields
        .get("content-length")
        .and_then(|value| value.parse::<u64>().ok())
        .filter(|length| *length > 0)
        .context("Missing archive Content-Length")?;
    let etag = fields
        .get("etag")
        .filter(|value| value.len() > 2 && value.starts_with('"') && value.ends_with('"'))
        .context("Missing strong archive ETag")?;
    ensure!(
        fields.get("accept-ranges") == Some(&"bytes"),
        "Archive does not support byte ranges"
    );
    Ok(RemoteArchive {
        url: url.into(),
        length,
        etag: (*etag).into(),
    })
}

fn archive_resume_offset(part: &Path, length: u64) -> Result<u64> {
    let mut file = match File::open(part) {
        Ok(file) => file,
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => return Ok(0),
        Err(error) => return Err(error.into()),
    };
    let offset = file.metadata()?.len();
    let mut prefix = [0; 4];
    let count = offset.min(4) as usize;
    file.read_exact(&mut prefix[..count])?;
    drop(file);
    if offset <= length
        && prefix[..count] == b"PK\x03\x04"[..count]
        && (offset < length || validate_regional_zip(part).is_ok())
    {
        return Ok(offset);
    }
    // A provider can return an HTTP 200 error page. Never append ZIP bytes to
    // that response, or keep retrying a complete part with an invalid trailer.
    eprintln!("Discarding invalid partial archive {}", part.display());
    fs::remove_file(part)?;
    Ok(0)
}

fn download_regional(path: &Path, url: &str) -> Result<()> {
    if path.exists() {
        return validate_regional_zip(path)
            .with_context(|| format!("Invalid cached {}", path.display()));
    }
    fs::create_dir_all(path.parent().context("Download has no parent")?)?;
    let lock = OpenOptions::new()
        .create(true)
        .truncate(false)
        .write(true)
        .open(path.with_extension("zip.lock"))?;
    lock.try_lock()
        .with_context(|| format!("Another process is downloading {}", path.display()))?;
    if path.exists() {
        return validate_regional_zip(path)
            .with_context(|| format!("Invalid cached {}", path.display()));
    }
    let part = path.with_extension("zip.part");
    let state = path.with_extension("zip.resume.json");
    let encoded = encode_url(url);
    let head = curl()
        .args(["--head", "--max-time", "45"])
        .arg(&encoded)
        .output()?;
    ensure!(
        head.status.success(),
        "HEAD failed for {url}: {}",
        String::from_utf8_lossy(&head.stderr)
    );
    let remote = archive_headers(url, std::str::from_utf8(&head.stdout)?)?;
    let old = read_json::<RemoteArchive>(&state).ok();
    if old.as_ref() != Some(&remote) {
        if part.exists() {
            fs::remove_file(&part)?;
        }
        let tmp = state.with_extension(format!("tmp.{}", std::process::id()));
        write_json(&tmp, &remote)?;
        fs::rename(&tmp, &state)?;
    }
    let offset = archive_resume_offset(&part, remote.length)?;
    if offset < remote.length {
        let mut command = curl();
        // If-Match protects both full and resumed transfers from a source change
        // since HEAD. Do not retry internally against an already-grown partial.
        let status = command
            .args([
                "--continue-at",
                "-",
                "--speed-limit",
                "16384",
                "--speed-time",
                "90",
                "--header",
            ])
            .arg(format!("If-Match: {}", remote.etag))
            .arg("--output")
            .arg(&part)
            .arg(&encoded)
            .status()?;
        ensure!(
            status.success(),
            "Download interrupted, partial retained at {}",
            part.display()
        );
    }
    ensure!(
        fs::metadata(&part)?.len() == remote.length,
        "Archive length differs from HEAD: {url}"
    );
    validate_regional_zip(&part).with_context(|| format!("Checking {url}"))?;
    fs::rename(&part, path)?;
    fs::remove_file(&state)?;
    Ok(())
}

fn als_archive_workers(value: Option<&OsStr>) -> Result<usize> {
    match value {
        None => Ok(1),
        Some(value) if value == "1" => Ok(1),
        Some(value) if value == "2" => Ok(2),
        Some(_) => bail!("RIFFY_BERLIN_ALS_WORKERS must be 1 or 2"),
    }
}

fn fetch_als_archives<T: Sync, R>(
    entries: &[T],
    parallelism: usize,
    fetch: impl Fn(&T) -> Result<()> + Sync,
    record: impl FnMut(&T) -> Result<R>,
) -> Result<Vec<R>> {
    let next = AtomicUsize::new(0);
    std::thread::scope(|scope| {
        let workers: Vec<_> = (0..parallelism.min(entries.len()))
            .map(|_| {
                scope.spawn(|| {
                    while let Some(entry) = entries.get(next.fetch_add(1, Ordering::Relaxed)) {
                        if let Err(error) = fetch(entry) {
                            // Keep any current transfer's valid part, and do
                            // not claim more regions after a download fails.
                            next.store(entries.len(), Ordering::Relaxed);
                            return Err(error);
                        }
                    }
                    Ok(())
                })
            })
            .collect();
        let mut result = Ok(());
        for worker in workers {
            let finished = worker
                .join()
                .map_err(|_| anyhow!("ALS archive worker panicked"))
                .and_then(|worker_result| worker_result);
            result = result.and(finished);
        }
        result
    })?;
    // Hash only after the whole ALS selection succeeds. A later regional
    // interruption must not force another read of an already cached archive.
    eprintln!(
        "ALS: all {} regional archives cached; recording manifest hashes",
        entries.len()
    );
    entries.iter().map(record).collect()
}

fn atom(root: &Path, bounds: Bounds, def: &Atom, fetch: bool) -> Result<Source> {
    let als_workers = if fetch && def.name == "ALS" {
        Some(als_archive_workers(
            std::env::var_os("RIFFY_BERLIN_ALS_WORKERS").as_deref(),
        )?)
    } else {
        None
    };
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
    let regional = !def.regions.is_empty();
    if regional {
        let expected: BTreeSet<_> = def
            .regions
            .iter()
            .map(|name| format!("{name}.zip"))
            .collect();
        let found: BTreeSet<_> = names.keys().copied().collect();
        ensure!(
            found
                .iter()
                .copied()
                .eq(expected.iter().map(String::as_str)),
            "Regional archive roster changed for {}",
            def.name
        );
    }
    let fetch_one = |(name, href): (&str, &str)| {
        let path = file_in(root, &format!("{}/{name}", def.name))?;
        if regional {
            download_regional(&path, href)
        } else {
            download(&path, href, validate_zip)
        }
    };
    let record_one = |(name, href): (&str, &str)| {
        record(root, format!("{}/{name}", def.name), href.into(), None)
    };
    let download_one = |entry| -> Result<Artifact> {
        if fetch {
            fetch_one(entry)?;
        }
        record_one(entry)
    };
    let mut files = Vec::with_capacity(names.len());
    let entries: Vec<_> = names.into_iter().collect();
    if let Some(workers) = als_workers {
        files = fetch_als_archives(
            &entries,
            workers,
            |&entry| {
                eprintln!("{}: fetching {}", def.name, entry.0);
                fetch_one(entry)
            },
            |&entry| record_one(entry),
        )?;
    } else if fetch && !regional {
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
        for entry in entries {
            if fetch {
                eprintln!("{}: fetching {}", def.name, entry.0);
            }
            files.push(download_one(entry)?);
        }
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
    let features = page["features"]
        .as_array()
        .context("Expected WFS features array")?;
    // GeoServer omits the CRS when there are exactly zero matched features.
    let empty_page =
        features.is_empty() && page["numberMatched"].as_u64() == Some(0) && page["crs"].is_null();
    ensure!(
        page["type"] == "FeatureCollection"
            && (page["crs"]["properties"]["name"] == WFS_CRS || empty_page),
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
    for def in ARCHIVES.iter().filter(|source| chosen(source.name)).chain(
        REGIONAL_ARCHIVES
            .iter()
            .filter(|source| selection.contains(source.name)),
    ) {
        let data = atom(root, bounds, def, fetch)?;
        eprintln!("{}: {} source archives", def.name, data.artifacts.len());
        sources.insert(def.name.to_string(), data);
    }
    for &(id, service, layer) in FEATURES.iter().filter(|source| chosen(source.0)).chain(
        ADDITIONAL_FEATURES
            .iter()
            .filter(|source| selection.contains(source.0)),
    ) {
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

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::{Condvar, Mutex};
    use std::time::Duration;

    #[test]
    fn als_parallelism_is_opt_in_and_capped() -> Result<()> {
        assert_eq!(als_archive_workers(None)?, 1);
        assert_eq!(als_archive_workers(Some(OsStr::new("1")))?, 1);
        assert_eq!(als_archive_workers(Some(OsStr::new("2")))?, 2);
        assert!(als_archive_workers(Some(OsStr::new("3"))).is_err());
        assert!(als_archive_workers(Some(OsStr::new(""))).is_err());
        Ok(())
    }

    #[test]
    fn als_downloads_overlap_without_hashing_until_all_are_ready() -> Result<()> {
        let regions = ["Mitte", "Nord", "Ost", "West"];
        let started = Mutex::new(0_usize);
        let parallel_transfer = Condvar::new();
        let active = AtomicUsize::new(0);
        let peak = AtomicUsize::new(0);
        let completed = AtomicUsize::new(0);
        let recorded = fetch_als_archives(
            &regions,
            2,
            |_| {
                let active_now = active.fetch_add(1, Ordering::SeqCst) + 1;
                peak.fetch_max(active_now, Ordering::SeqCst);
                let mut count = started.lock().unwrap();
                *count += 1;
                let pair = (*count).div_ceil(2) * 2;
                parallel_transfer.notify_all();
                let (_count, wait) = parallel_transfer
                    .wait_timeout_while(count, Duration::from_secs(5), |count| *count < pair)
                    .unwrap();
                ensure!(!wait.timed_out(), "Second download did not start");
                active.fetch_sub(1, Ordering::SeqCst);
                completed.fetch_add(1, Ordering::SeqCst);
                Ok(())
            },
            |name| {
                assert_eq!(completed.load(Ordering::SeqCst), regions.len());
                Ok(*name)
            },
        )?;
        assert_eq!(peak.load(Ordering::SeqCst), 2);
        assert_eq!(recorded, regions);
        Ok(())
    }

    #[test]
    fn incomplete_als_selection_does_not_hash_finished_regions() {
        let attempted = AtomicUsize::new(0);
        let recorded = AtomicUsize::new(0);
        let result = fetch_als_archives(
            &["cached", "interrupted", "later"],
            1,
            |name| {
                attempted.fetch_add(1, Ordering::Relaxed);
                ensure!(*name != "interrupted", "Partial retained");
                Ok(())
            },
            |name| {
                recorded.fetch_add(1, Ordering::Relaxed);
                Ok(*name)
            },
        );
        assert_eq!(result.unwrap_err().to_string(), "Partial retained");
        assert_eq!(attempted.load(Ordering::Relaxed), 2);
        assert_eq!(recorded.load(Ordering::Relaxed), 0);
    }

    #[test]
    fn final_archive_response_binds_resume_to_a_strong_validator() {
        let headers = concat!(
            "HTTP/1.1 302 Found\r\ncontent-length: 9\r\netag: \"old\"\r\n\r\n",
            "HTTP/2 200\r\nContent-Length: 59620421462\r\nETag: \"current\"\r\nAccept-Ranges: bytes\r\n\r\n",
        );
        let archive = archive_headers("https://example.test/large.zip", headers).unwrap();
        assert_eq!(archive.length, 59_620_421_462);
        assert_eq!(archive.etag, "\"current\"");
        assert!(archive_headers(
            "https://example.test",
            &headers.replace("\"current\"", "W/\"current\"")
        )
        .is_err());
        assert!(archive_headers(
            "https://example.test",
            &headers.replace("Accept-Ranges: bytes", "Accept-Ranges: none")
        )
        .is_err());
    }

    #[test]
    fn archive_resume_discards_http_error_bodies_and_keeps_zip_prefixes() -> Result<()> {
        let root = std::env::temp_dir().join(format!("riffy-fetch-resume-{}", std::process::id()));
        fs::create_dir(&root)?;
        let part = root.join("archive.zip.part");
        let expected = 600;
        fs::write(&part, b"PK\x03\x04still downloading")?;
        assert_eq!(archive_resume_offset(&part, expected)?, 21);
        fs::write(&part, b"<html>Request Rejected</html>")?;
        assert_eq!(archive_resume_offset(&part, expected)?, 0);
        assert!(!part.exists());
        fs::write(&part, b"PK\x03\x04")?;
        assert_eq!(archive_resume_offset(&part, 4)?, 0);
        assert!(!part.exists());
        fs::remove_dir(&root)?;
        Ok(())
    }
}
