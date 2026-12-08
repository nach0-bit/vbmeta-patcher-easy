# VBMeta Patcher Easy 🛠️

![Version](https://img.shields.io/badge/version-4.0.0-blue)
![Python](https://img.shields.io/badge/python-3.8%2B-green)
![Platform](https://img.shields.io/badge/platform-Windows%20%7C%20Linux%20%7C%20macOS-lightgrey)
[![Telegram](https://img.shields.io/badge/Telegram-Join%20Group-2CA5E0?style=flat&logo=telegram)](https://t.me/VbmetaPatcherEasy)

An open-source, pure-Python tool to **create, patch, inspect, pack for Odin, and flash** Android Verified Boot 2.0 (`vbmeta`) images across devices with an unlocked bootloader (**MediaTek, Qualcomm, Exynos, Tensor, Unisoc**, and more).

> **⚠️ Warning:** Disabling AVB/verified boot, modifying partitions, or wiping `metadata` / `userdata` is destructive and irreversible. Always back up your important data and double-check your target device serial and bootloader status before confirming any operation.

---

## ✨ What's New in v4.0.0

* **Universal Branding (`vbmeta-patcher-easy`):** Evolved from a MediaTek-focused helper into a full multi-SoC AVB 2.0 tool.
* **Zero External Python Dependencies:** Pure-Python AVB 2.0 engine using `struct`—no `avbtool.py` and no `cryptography` package required.
* **Three Ways to Use It:**
  * **Desktop GUI (`tkinter`)** when launched without arguments.
  * **Interactive Console Menu** (`menu` subcommand or automatic fallback when `tkinter` is unavailable).
  * **Full CLI Subcommands** (`create`, `patch`, `info`, `flash`, `odin`).
* **Safer Fastboot Flashing Workflow:**
  * Automatic A/B vs. single-slot detection (`--slot all` when applicable).
  * Flashes `vbmeta` first and aborts immediately if it fails—before touching `metadata` or `userdata`.
  * Automatic handling of optional `vbmeta_system`, `vbmeta_vendor`, and `vbmeta_system_ext` partitions.
  * Optional flashing of patched `boot.img` and `init_boot.img` (GKI devices).
  * Built-in `--dry-run` simulation mode.
* **Odin `.tar` Packaging:** Converts `vbmeta.img` into a USTAR `.tar` archive ready for Samsung Download Mode (AP slot).
* **Bilingual Interface:** Auto-detects English (`en`) or Spanish (`es`), or lets you override with `--lang en|es`.

---

## 📦 Requirements

* **Python 3.8+** installed on your system.
* **Android Platform Tools (`fastboot`)**:
  * Installed in your system `PATH`, placed next to the script, inside a `platform-tools/` folder, or provided via `--fastboot`.
* **Unlocked Bootloader** on the target device (required to flash unsigned/modified `vbmeta` or patched boot images).
* *Optional:* `tkinter` (`python3-tkinter` on Fedora/RHEL, `python3-tk` on Debian/Ubuntu) for the graphical interface.

---

## 📥 Installation

No build steps or external Python packages are required. You can get the tool using any of the following methods:

### Option 1: Clone with Git (Recommended)
```bash
git clone https://github.com/nach0-bit/vbmeta-patcher-easy
```

### Option 2: Direct Script Download (Terminal)
If you only want the standalone script:
```bash
curl -O https://raw.githubusercontent.com/nach0-bit/vbmeta-patcher-easy/refs/heads/main/vbmeta_patcher.py
# Or using wget:
# wget https://raw.githubusercontent.com/nach0-bit/vbmeta-patcher-easy/refs/heads/main/vbmeta_patcher.py
```

### Option 3: Download ZIP (No Git required)
1. Click the green **`<> Code`** button at the top of this repository.
2. Select **`Download ZIP`**.
3. Extract the archive and open a terminal inside the extracted folder.

---

## 🚀 Usage

### 1. Graphical Interface (Default)
```bash
python vbmeta_patcher.py
```

### 2. Interactive Console Menu
```bash
python vbmeta_patcher.py menu
```

### 3. CLI Subcommands

```bash
# Create a new unsigned vbmeta with verification disabled (flags=2)
python vbmeta_patcher.py create --flags 2 --padding 4096 -o vbmeta_mod.img

# Patch the flags of an existing vbmeta dump
python vbmeta_patcher.py patch dump.img --flags 2 -o vbmeta_patched.img

# Inspect an AVB0 vbmeta header
python vbmeta_patcher.py info vbmeta.img

# Flash via fastboot (with optional patched boot/init_boot, data wipe, or dry-run)
python vbmeta_patcher.py flash [vbmeta.img] --boot boot.img --init-boot init_boot.img --wipe --dry-run

# Export a vbmeta.img into a .tar archive for Samsung Odin
python vbmeta_patcher.py odin vbmeta.img -o vbmeta.tar
```

Force a specific interface language anytime with:
```bash
python vbmeta_patcher.py --lang en
python vbmeta_patcher.py --lang es
```

---

## 🚩 AVB Flags Reference

| Flag | Constant | Effect |
| :--- | :--- | :--- |
| `0` | Normal | Standard verified boot behavior |
| `1` | `HASHTREE_DISABLED` | Disables `dm-verity` hashtree verification |
| `2` | `VERIFICATION_DISABLED` | Disables AVB verification **(recommended for root / Custom ROMs / GSIs)** |
| `3` | `1 \| 2` | Disables both hashtree and verification |

---

## 📝 Logs & Troubleshooting

* Detailed execution logs are saved automatically to `vbmeta_patcher.log` in the script directory.
* **Linux:** If `fastboot` does not detect your device, verify your `udev` rules (or test with `sudo`).
* **Windows:** Make sure the Google/OEM USB bootloader drivers are installed.

---

## ⚠️ Disclaimer

**USE AT YOUR OWN RISK.**  
Modifying device partitions, disabling Android Verified Boot (AVB), and rooting carry inherent risks. Use this tool only on devices you own or are authorized to modify, and always back up your data first. The authors and contributors are not responsible for bricked devices, bootloops, data loss, or any other damage.
