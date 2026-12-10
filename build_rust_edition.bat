@echo off
setlocal
pushd "%~dp0rust-edition" || goto :err
where cargo >nul 2>nul || goto :missing
cargo build --locked --release --package cxw-rust-edition-engine --bin cxw-minecraft-rust-edition
if errorlevel 1 goto :err
if not exist "target\release\cxw-minecraft-rust-edition.exe" goto :err
popd
echo Native Rust rewrite prototype created.
exit /b 0

:missing
echo Rust Cargo is required. Install the stable Rust toolchain to build the Rust rewrite prototype.
popd
exit /b 1

:err
popd
echo Rust rewrite build failed.
exit /b 1
