@echo off
setlocal
cd /d "%~dp0"
if not exist "rust-edition\Cargo.toml" goto :nosub
pushd "%~dp0rust-edition" || goto :err
where cargo >nul 2>nul || goto :missing
cargo build --locked --release -p horizon-game --bin CxW-Rust-System -p horizon-prepare --bin CxW-Rust-System-Prepare
if errorlevel 1 goto :err
if not exist "target\release\CxW-Rust-System.exe" goto :err
if not exist "target\release\CxW-Rust-System-Prepare.exe" goto :err
popd
echo CxW Rust System created: rust-edition\target\release\CxW-Rust-System.exe (+ CxW-Rust-System-Prepare.exe)
exit /b 0

:nosub
echo Submodule rust-edition (CxW-Rust-System) is not initialized. Run: git submodule update --init --recursive
exit /b 1

:missing
echo Rust Cargo is required. Install the stable Rust toolchain to build CxW Rust System.
popd
exit /b 1

:err
popd
echo CxW Rust System build failed.
exit /b 1
