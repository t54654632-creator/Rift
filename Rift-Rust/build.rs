fn main() {
    println!("cargo:rerun-if-changed=rift_icon.ico");
    let mut r = winresource::WindowsResource::new();
    if let Ok(p) = std::env::var("WINDRES") {
        r.set_windres_path(&p);
    }
    if let Ok(p) = std::env::var("AR") {
        r.set_ar_path(&p);
    }
    r.set_icon("rift_icon.ico")
        .set("ProductName", "Rift")
        .set("FileDescription", "Rift • Rust")
        .compile()
        .unwrap();
}
