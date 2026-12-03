use crate::{fetch::sha, file_in, read_json, write_json};
use anyhow::{ensure, Context, Result};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use sha2::{Digest, Sha256};
use std::fs::{self, File, OpenOptions};
use std::path::{Path, PathBuf};

pub struct Work {
    directory: PathBuf,
    _lock: File,
}

fn is_directory(path: &Path) -> Result<bool> {
    match fs::symlink_metadata(path) {
        Ok(metadata) => {
            ensure!(
                metadata.is_dir(),
                "Expected an ordinary directory at {}",
                path.display()
            );
            Ok(true)
        }
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => Ok(false),
        Err(error) => Err(error.into()),
    }
}

impl Work {
    pub fn open(output: &Path, inputs: &Value) -> Result<Self> {
        ensure!(
            fs::symlink_metadata(output).is_err(),
            "Output already exists: {}",
            output.display()
        );
        let name = output
            .file_name()
            .and_then(|name| name.to_str())
            .context("Invalid output name")?;
        let directory = output.with_file_name(format!(".{name}.riffy-checkpoint"));
        if !is_directory(&directory)? {
            fs::create_dir(&directory)?;
        }
        let lock = OpenOptions::new()
            .create(true)
            .truncate(false)
            .read(true)
            .write(true)
            .open(directory.join("lock"))?;
        lock.try_lock()
            .with_context(|| format!("Another run holds {}", directory.display()))?;
        let receipt = directory.join("inputs.json");
        if receipt.exists() {
            ensure!(
                read_json::<Value>(&receipt)? == *inputs,
                "Checkpoint inputs or algorithm changed at {}",
                directory.display()
            );
        } else {
            let pending = directory.join("inputs.pending");
            if pending.exists() {
                fs::remove_file(&pending)?;
            }
            write_json(&pending, inputs)?;
            fs::rename(pending, receipt)?;
        }
        Ok(Self {
            directory,
            _lock: lock,
        })
    }

    pub fn existing(&self, name: &str) -> Result<Option<PathBuf>> {
        let path = file_in(&self.directory, name)?;
        Ok(is_directory(&path)?.then_some(path))
    }

    pub fn stage(&self, name: &str, visit: impl FnOnce(&Path) -> Result<()>) -> Result<PathBuf> {
        let complete = file_in(&self.directory, name)?;
        ensure!(
            !is_directory(&complete)?,
            "Checkpoint stage already completed: {name}"
        );
        let pending = file_in(&self.directory, &format!("{name}.pending"))?;
        if is_directory(&pending)? {
            // The exclusive checkpoint lock rules out another active writer.
            fs::remove_dir_all(&pending)?;
        }
        fs::create_dir(&pending)?;
        visit(&pending)?;
        fs::rename(pending, &complete)?;
        Ok(complete)
    }

    pub fn publish(&self, staged: &Path, output: &Path) -> Result<()> {
        ensure!(
            fs::symlink_metadata(output).is_err(),
            "Output already exists: {}",
            output.display()
        );
        fs::rename(staged, output)?;
        Ok(())
    }
}

pub fn algorithm(parts: &[&[u8]]) -> String {
    let mut digest = Sha256::new();
    for part in parts {
        digest.update((part.len() as u64).to_le_bytes());
        digest.update(part);
    }
    format!("{:x}", digest.finalize())
}

#[derive(Deserialize, Serialize)]
pub struct FileStamp {
    sha256: String,
    bytes: u64,
}

impl FileStamp {
    pub fn seal(path: &Path) -> Result<Self> {
        let metadata = fs::symlink_metadata(path)?;
        ensure!(
            metadata.is_file(),
            "Expected an ordinary checkpoint file at {}",
            path.display()
        );
        Ok(Self {
            sha256: sha(path)?,
            bytes: metadata.len(),
        })
    }

    pub fn verify(&self, path: &Path) -> Result<()> {
        let observed = Self::seal(path)?;
        ensure!(
            observed.sha256 == self.sha256 && observed.bytes == self.bytes,
            "Checkpoint file changed: {}",
            path.display()
        );
        Ok(())
    }

    pub fn sha256(&self) -> &str {
        &self.sha256
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn interrupted_stage_is_replaced_and_inputs_are_pinned() {
        let directory = std::env::temp_dir().join(format!(
            "riffy-checkpoint-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        fs::create_dir(&directory).unwrap();
        let output = directory.join("finished");
        let inputs = json!({"source": "fixture"});
        let first = Work::open(&output, &inputs).unwrap();
        assert!(Work::open(&output, &inputs).is_err());
        let rejected = first.stage("part", |pending| -> Result<()> {
            fs::write(pending.join("partial"), b"unfinished")?;
            anyhow::bail!("interrupted");
        });
        assert!(rejected.is_err());
        drop(first);
        assert!(Work::open(&output, &json!({"source":"changed"})).is_err());
        let resumed = Work::open(&output, &inputs).unwrap();
        let recovered = resumed
            .stage("part", |pending| {
                assert!(!pending.join("partial").exists());
                Ok(())
            })
            .unwrap();
        assert_eq!(resumed.existing("part").unwrap(), Some(recovered.clone()));
        resumed.publish(&recovered, &output).unwrap();
        assert!(output.is_dir());
        let artifact = output.join("artifact");
        fs::write(&artifact, b"before").unwrap();
        let stamp = FileStamp::seal(&artifact).unwrap();
        stamp.verify(&artifact).unwrap();
        fs::write(&artifact, b"after!").unwrap();
        assert!(stamp.verify(&artifact).is_err());
        drop(resumed);
        fs::remove_dir_all(directory).unwrap();
    }
}
