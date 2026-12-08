//! Fulcrum CLI — E0: `fulcrum inspect <file.gguf>`.
//!
//! Печатает шапку, метаданье и таблицу тензоров; данные тензоров не читает.

use fulcrum_gguf::GgufFile;

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let mut it = args.into_iter();
    let cmd = it.next();
    let arg = it.next();
    let extra = it.next();

    match (cmd.as_deref(), arg, extra) {
        (Some("inspect"), Some(path), None) => inspect(&path),
        (Some("-h") | Some("--help"), None, None) | (None, None, None) => {
            println!("fulcrum — E0 (inspect)");
            println!("usage: fulcrum inspect <file.gguf>");
        }
        _ => {
            eprintln!("usage: fulcrum inspect <file.gguf>");
            std::process::exit(2);
        }
    }
}

fn inspect(path: &str) {
    let g = match GgufFile::open(path) {
        Ok(g) => g,
        Err(e) => {
            eprintln!("ошибка: {path}: {e}");
            std::process::exit(1);
        }
    };

    println!("file:         {path}");
    println!("gguf version: {}", g.version);
    println!("alignment:    {}", g.alignment);
    println!("data offset:  {}", g.data_offset);
    println!("tensors:      {}", g.tensors.len());
    println!("metadata:     {}", g.metadata.len());

    println!("\n== metadata ==");
    let mut keys: Vec<&String> = g.metadata.keys().collect();
    keys.sort();
    for k in keys {
        let v = &g.metadata[k];
        println!("  {k} = {}", v.display());
    }

    println!("\n== tensors ==");
    println!("  {:<40} {:<18} {:<6} {}", "name", "shape", "dtype", "bytes");
    for t in &g.tensors {
        let shape: Vec<String> = t.dims.iter().map(|d| d.to_string()).collect();
        let shape = format!("[{}]", shape.join(", "));
        let dt = t.dtype_enum().map(|d| d.name().to_string()).unwrap_or_else(|| format!("?({})", t.dtype));
        let nbytes = t.nbytes().map(|n| n.to_string()).unwrap_or_else(|| "quant".to_string());
        println!("  {:<40} {:<18} {:<6} {}", trunc(&t.name, 40), trunc(&shape, 18), dt, nbytes);
    }
}

fn trunc(s: &str, max: usize) -> String {
    if s.chars().count() <= max {
        return s.to_string();
    }
    let cut: String = s.chars().take(max.saturating_sub(1)).collect();
    format!("{cut}…")
}
