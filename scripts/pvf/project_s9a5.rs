//! Offline attribute projection through the S9A5 server resource library.
use s9_resources::pvf::Archive;
use serde_json::{Value, json};
use std::{collections::{BTreeMap, HashSet}, env, io::{self, Write}, path::Path};

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let args: Vec<_> = env::args().collect();
    let mut archive = Archive::open(Path::new(&args[1]))?;
    let tags: HashSet<_> = args[2].split('|').collect();
    let limit = args.get(3).map_or(Ok(usize::MAX), |v| v.parse())?;
    let mut output = io::BufWriter::new(io::stdout().lock());
    let mut totals = BTreeMap::new();
    let mut strings = BTreeMap::new();
    let kinds = ["stackable", "equipment", "quest", "dungeon", "map", "npc", "monster"];
    archive.index(&kinds.iter().map(|kind| format!("list/{kind}.lst")).collect::<Vec<_>>())?;
    let registry = archive.read_list("list/n_string.lst")?;
    archive.index(&registry.values().cloned().collect::<Vec<_>>())?;
    for (table, path) in registry {
        if let Ok(data) = archive.read_text(&path) {
            for line in data.lines().filter(|s| !s.starts_with("//")) {
                if let Some((key, value)) = line.split_once('>') {
                    let key = key.trim().trim_start_matches('\u{feff}');
                    if !key.is_empty() && !value.is_empty() {
                        strings.insert(format!("<{table}::{key}>"), value.trim().to_owned());
                    }
                }
            }
        }
    }
    for kind in kinds {
        let entries = archive.read_list(&format!("list/{kind}.lst"))?;
        totals.insert(kind, entries.len().min(limit));
        let mut paths = BTreeMap::<String, Vec<i32>>::new();
        for (id, path) in entries.into_iter().take(limit) {
            let path = path.replace('\\', "/").trim_matches('/').to_ascii_lowercase();
            let root = kind;
            let path = if matches!(kind, "equipment" | "stackable") && !path.starts_with(&format!("{root}/"))
                && !path.starts_with("contents/") && !path.starts_with("live/") {
                format!("{root}/{path}")
            } else { path };
            paths.entry(path).or_default().push(id);
        }
        archive.index(&paths.keys().cloned().collect::<Vec<_>>())?;
        let mut selected = Vec::new();
        for (path, ids) in &paths {
            let status = if !archive.contains(path)? { "missing" }
                else if matches!(kind, "map" | "npc" | "monster") { "listed" }
                else { selected.push(path.clone()); continue };
            for id in ids {
                writeln!(output, "{}", json!([kind, id, path, status, {}]))?;
            }
        }
        archive.visit_tokens(&selected, |path, tokens| {
            let mut fields = BTreeMap::<String, Vec<Vec<Value>>>::new();
            let mut current = None;
            let mut is_name = false;
            for token in tokens {
                let text = token.text.as_deref().unwrap_or_default();
                if token.kind == 3 {
                    let name = text.to_ascii_lowercase();
                    is_name = name == "[name]";
                    current = if tags.contains(name.as_str()) {
                        let list = fields.entry(name).or_default();
                        list.push(vec![]);
                        list.last_mut()
                    } else { None };
                } else if let Some(values) = &mut current {
                    values.push(match token.kind {
                        0 => json!(token.value),
                        6 | 8 if is_name => json!(strings.get(text).map_or(text, String::as_str)),
                        6 | 8 => json!(text),
                        _ => Value::Null,
                    });
                }
            }
            for id in &paths[path] {
                writeln!(output, "{}", json!([kind, id, path, "parsed", fields]))?;
            }
            Ok(())
        })?;
    }
    writeln!(output, "{}", json!(["S9A5", totals]))?;
    output.flush()?;
    Ok(())
}
