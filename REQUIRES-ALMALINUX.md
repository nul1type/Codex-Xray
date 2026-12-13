# Требования для сборки на AlmaLinux (9 / 10)

Инструкция по подготовке окружения для сборки `codex-xray-ffi` на AlmaLinux (`x86_64`).

## 1. Системные пакеты

```bash
sudo dnf install -y \
  git curl tar gzip coreutils diffutils util-linux \
  python3 \
  gcc gcc-c++ make cmake perl pkgconf-pkg-config \
  openssl-devel bzip2-devel
```

- Для запуска юнит-тестов `test_prepare.py` нужен Python 3.11+. На AlmaLinux 9 системный `python3` — это 3.9 (для `prepare.py` его достаточно), но для тестов можно дополнительно поставить:
  ```bash
  sudo dnf install -y python3.11
  python3.11 -m unittest -v test_prepare
  ```
- На AlmaLinux 10 системный `python3` уже новее 3.11.

## 2. Rust (через rustup)

Системный `rust` из репозиториев AlmaLinux слишком старый для `codex-rs` (требуется тулчейн из `codex-rs/rust-toolchain.toml`, для `0.177.4` это `1.99.1`). Ставьте через `rustup` — он сам подтянет точную нужную версию:

```bash
curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y
source "$HOME/.cargo/env"
```

## 3. Go 1.26+

В `bridge/go/go.mod` требуется **Go 1.26 или новее** (пакет `golang` из репозиториев AlmaLinux старее). Установите актуальный стабильный Go с `go.dev`:

```bash
GO_VERSION=$(curl -fsSL 'https://go.dev/VERSION?m=text' | head -n 1)
curl -fLsS -o /tmp/go.tar.gz "https://go.dev/dl/${GO_VERSION}.linux-amd64.tar.gz"
sudo rm -rf /usr/local/go
sudo tar -C /usr/local -xzf /tmp/go.tar.gz
rm -f /tmp/go.tar.gz
export PATH="/usr/local/go/bin:$PATH"
go version
```

Чтобы `go` был доступен в новых сессиях, добавьте `export PATH="/usr/local/go/bin:$PATH"` в `~/.bashrc`.

## 4. Сборка

Проверка последнего стабильного тега и сборка:

```bash
./update.sh --check
./update.sh
```

Или сборка конкретной версии:

```bash
CODEX_XRAY_VERSION=0.177.4 ./build.sh
```

### Если на сервере мало ОЗУ (4–8 ГБ)

Добавьте swap (минимум 4–8 ГБ) и ограничьте параллелизм:

```bash
CARGO_BUILD_JOBS=2 GOMAXPROCS=2 ./update.sh
```

Если памяти не хватает именно на этапе линковки release-профиля, можно дополнительно отключить LTO:

```bash
CARGO_BUILD_JOBS=2 CARGO_PROFILE_RELEASE_LTO=off ./update.sh
```

## 5. Перенос собранного бинарника на другую Linux-машину (например, Arch)

Копируйте **оба файла** из `dist/current/` вместе:

- `dist/current/codex`
- `dist/current/codex-code-mode-host`

Бинарник, собранный на AlmaLinux 9/10, динамически линкуется с `glibc`, `libssl.so.3`, `libcrypto.so.3` и `libbz2.so.1`. На целевой машине с Arch Linux для запуска должны стоять `bzip2` и `openssl-3` (обычно уже установлены).
