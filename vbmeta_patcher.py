#!/usr/bin/env python3
"""
VBMeta Patcher Easy  v4.0.0
===========================
License: Apache-2.0

Create, patch, inspect and flash vbmeta images (Android Verified Boot 2.0)
on any device with an unlocked bootloader (MediaTek, Qualcomm, Exynos,
Tensor, Unisoc...).

  * Pure Python: no avbtool.py, no external modules (Python 3.8+).
  * create : build an unsigned vbmeta with the flags you want (0-3).
  * patch  : change only the flags of an existing vbmeta dump.
  * info   : show the header of any vbmeta.
  * flash  : fastboot flash (A/B, several devices, vbmeta_system/_vendor/
             _system_ext, optional patched boot / init_boot, optional wipe,
             --dry-run). Everything is flashed first and data wiped LAST.
  * odin   : pack vbmeta.img into a .tar for Odin (Samsung).
  * GUI (tkinter) when run without arguments, console menu as fallback.
  * Spanish / English (auto, or --lang es|en).

AVB flags: 0 = normal, 1 = HASHTREE_DISABLED (dm-verity off),
           2 = VERIFICATION_DISABLED (recommended), 3 = both.

Usage:
  python vbmeta_patcher.py                    GUI (or console menu)
  python vbmeta_patcher.py menu               console menu
  python vbmeta_patcher.py create [--flags 2] [--padding 4096] [-o out.img]
  python vbmeta_patcher.py patch  dump.img [--flags 2] [-o out.img]
  python vbmeta_patcher.py info   vbmeta.img
  python vbmeta_patcher.py flash  [vbmeta.img] [--wipe] [--boot boot.img]
                                      [--init-boot init_boot.img] [--dry-run] [-y]
  python vbmeta_patcher.py odin   vbmeta.img [-o vbmeta.tar]

WARNING: flashing disables verified boot and may require wiping userdata.
Use it only on your own devices and back up first.
"""

from __future__ import annotations

import argparse
import ctypes
import datetime
import locale
import os
import queue
import re
import shlex
import shutil
import struct
import subprocess
import sys
import tarfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

try:  # GUI is optional
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
    from tkinter import font as tkfont
    from tkinter.scrolledtext import ScrolledText

    HAVE_TK = True
except Exception:  # ImportError, or a broken Tcl install
    HAVE_TK = False

VERSION = "4.0.0"
BASE_DIR = (Path(sys.executable).resolve().parent
            if getattr(sys, "frozen", False) else Path(__file__).resolve().parent)
DEFAULT_OUT = BASE_DIR / "vbmeta_mod.img"
LOG_FILE = BASE_DIR / "vbmeta_patcher.log"
OPTIONAL_VBMETA = ("vbmeta_system", "vbmeta_vendor", "vbmeta_system_ext")
BOOT_NAMES = (("init_boot.img", "init_boot"), ("boot.img", "boot"))
DEFAULT_PADDING = 4096
PAUSE_ON_EXIT = False


# ------------------------------------------------------------------
# i18n  (key -> (English, Spanish))
# ------------------------------------------------------------------
def detect_lang() -> str:
    for var in ("LC_ALL", "LC_MESSAGES", "LANG"):
        value = os.environ.get(var, "")
        if value:
            return "es" if value.lower().startswith("es") else "en"
    try:
        loc = (locale.getlocale()[0] or "").lower()
    except Exception:
        loc = ""
    return "es" if loc.startswith(("es", "spanish")) else "en"


LANG = detect_lang()

_T = {
    # --- general
    "app_title": ("VBMeta Patcher Easy", "VBMeta Patcher Easy"),
    "cancelled": ("Cancelled before the next step.", "Cancelado antes del siguiente paso."),
    "dry_note": ("DRY RUN: nothing is sent to the device.", "SIMULACRO: no se envía nada al dispositivo."),
    "cmd_missing": ("Cannot run '{exe}': {err}", "No se puede ejecutar '{exe}': {err}"),
    "file_missing": ("File not found: {path}", "No se encontró el archivo: {path}"),
    "file_err": ("File error: {err}", "Error de archivo: {err}"),
    "need_input": ("Choose an input vbmeta file first.", "Elige primero un archivo vbmeta de entrada."),
    "bad_flags": ("Flags must be between 0 and 3.", "Los flags deben estar entre 0 y 3."),
    "bad_padding": ("Padding must be a positive number.", "El padding debe ser un número positivo."),
    "too_small": ("File too small to be a vbmeta.", "El archivo es demasiado pequeño para ser un vbmeta."),
    "bad_magic": ("Not an AVB vbmeta (missing 'AVB0' header).", "No es un vbmeta AVB (falta la cabecera 'AVB0')."),
    # --- vbmeta info
    "i_libavb": ("Required libavb version", "Versión libavb requerida"),
    "i_release": ("Release string", "Release string"),
    "i_algo": ("Algorithm", "Algoritmo"),
    "i_flags": ("Flags", "Flags"),
    "i_rollback": ("Rollback index", "Rollback index"),
    "i_auth": ("Authentication block", "Bloque de autenticación"),
    "i_aux": ("Auxiliary block", "Bloque auxiliar"),
    "i_desc": ("Descriptors", "Descriptores"),
    "i_size": ("File size", "Tamaño del archivo"),
    "i_empty": ("(empty)", "(vacío)"),
    "i_bytes": ("{n} bytes", "{n} bytes"),
    "i_trunc": ("The file looks truncated (at least {n} bytes expected).",
                "El archivo parece truncado (se esperaban al menos {n} bytes)."),
    "algo_none": ("NONE (unsigned)", "NONE (sin firmar)"),
    "flags_none": ("none (normal verification)", "ninguno (verificación normal)"),
    "flags_unknown": ("unknown(0x{extra})", "desconocidos(0x{extra})"),
    # --- create / patch / odin
    "created": ("{name} created ({size} bytes, flags={flags}: {text}).",
                "{name} creado ({size} bytes, flags={flags}: {text})."),
    "p_signed": ("This vbmeta is SIGNED. Changing its flags invalidates the signature: it only works with an "
                 "unlocked bootloader. If it does not boot, create a new unsigned one instead.",
                 "Este vbmeta está FIRMADO. Cambiar sus flags invalida la firma: solo funciona con el "
                 "bootloader desbloqueado. Si no arranca, crea uno nuevo sin firmar."),
    "p_same": ("The vbmeta already had those flags; the copy is generated anyway.",
               "El vbmeta ya tenía esos flags; se genera igualmente la copia."),
    "p_backup": ("Backup: {path}", "Copia de seguridad: {path}"),
    "p_done": ("{name} ready (flags {old} -> {new}: {text}).", "{name} listo (flags {old} -> {new}: {text})."),
    "odin_done": ("{name} created. Load it in Odin (AP slot) in Download mode.",
                  "{name} creado. Cárgalo en Odin (ranura AP) en modo Download."),
    # --- warnings / confirmation
    "warn_title": ("WARNING: THE NEXT STEPS ARE IRREVERSIBLE", "ADVERTENCIA: LOS SIGUIENTES PASOS SON IRREVERSIBLES"),
    "w_vbmeta": ("vbmeta {name} will be flashed with flags={flags} ({text})",
                 "Se flasheará el vbmeta {name} con flags={flags} ({text})"),
    "w_fbflags": ("fastboot will also add --disable-verity --disable-verification",
                  "fastboot añadirá además --disable-verity --disable-verification"),
    "w_wipe": ("The metadata partition will be erased and ALL user data wiped (fastboot -w)",
               "Se borrará la partición metadata y TODOS los datos de usuario (fastboot -w)"),
    "w_boot": ("Patched images will be flashed: {names}", "Se flashearán imágenes parcheadas: {names}"),
    "w_target": ("Target device: {serial} ({product}) - double-check it is the right one",
                 "Dispositivo objetivo: {serial} ({product}) - verifica que sea el correcto"),
    "w_locked": ("The bootloader reports LOCKED - flashing will most likely fail",
                 "El bootloader reporta BLOQUEADO - el flasheo probablemente fallará"),
    "w_dry": ("DRY RUN: commands are only printed, not executed",
              "SIMULACRO: los comandos solo se muestran, no se ejecutan"),
    "w_backup": ("Back up anything you need BEFORE continuing", "Haz copia de lo que necesites ANTES de continuar"),
    "ask_yes": ("Type YES to continue, anything else to abort: ",
                "Escribe YES para continuar, cualquier otra cosa para abortar: "),
    "ask_found_img": ("'{name}' found. Type YES to flash it, ENTER to skip: ",
                      "Se encontró '{name}'. Escribe YES para flashearlo, ENTER para omitir: "),
    "ask_wipe": ("\nWipe metadata + userdata? Often NEEDED if the phone already had encrypted data.\n"
                 "Type YES to wipe ALL data, ENTER to keep it: ",
                 "\n¿Borrar metadata + userdata? Suele ser NECESARIO si el teléfono ya tenía datos cifrados.\n"
                 "Escribe YES para borrar TODOS los datos, ENTER para conservarlos: "),
    "ask_fbflags": ("Type YES to add fastboot's --disable-verity --disable-verification, ENTER to skip: ",
                    "Escribe YES para añadir --disable-verity --disable-verification de fastboot, ENTER para no: "),
    "aborted": ("Aborted. Nothing was flashed or erased.", "Cancelado. No se flasheó ni borró nada."),
    # --- image step
    "step_build": ("Creating {name} (flags={flags}: {desc})", "Creando {name} (flags={flags}: {desc})"),
    "step_use": ("Using existing {name}", "Usando el existente {name}"),
    "using_flags": ("Image flags: {flags} ({text})", "Flags de la imagen: {flags} ({text})"),
    # --- device
    "fb_missing": ("'fastboot' not found. Install Android Platform Tools, put it next to this script, or use --fastboot PATH.",
                   "No se encontró 'fastboot'. Instala Android Platform Tools, ponlo junto al script o usa --fastboot RUTA."),
    "fb_found": ("Using fastboot: {path}", "Usando fastboot: {path}"),
    "waiting": ("Waiting for a device in FASTBOOT mode (Ctrl+C to cancel)...",
                "Esperando un dispositivo en modo FASTBOOT (Ctrl+C para cancelar)..."),
    "no_device": ("No device in fastboot mode found.", "No se encontró ningún dispositivo en modo fastboot."),
    "no_device_hint": ("Still nothing. Linux: check udev rules (or try sudo). Windows: install the Google/OEM USB driver.",
                       "Sigue sin aparecer. Linux: revisa las reglas udev (o prueba con sudo). Windows: instala el driver USB de Google/OEM."),
    "multi_device": ("Several devices connected. Pick one:", "Hay varios dispositivos conectados. Elige uno:"),
    "multi_need_serial": ("Several devices connected - pass one with --serial.",
                          "Hay varios dispositivos conectados - indica uno con --serial."),
    "pick_device": ("Device number: ", "Número de dispositivo: "),
    "device_found": ("Device detected: {serial}", "Dispositivo detectado: {serial}"),
    "info_line": ("Product: {product} | Bootloader: {unlocked} | Slots: {slots}",
                  "Producto: {product} | Bootloader: {unlocked} | Slots: {slots}"),
    "unlocked_yes": ("unlocked", "desbloqueado"),
    "unlocked_no": ("LOCKED", "BLOQUEADO"),
    "unlocked_unk": ("unknown", "desconocido"),
    "slots_ab": ("A/B device - vbmeta will be flashed to BOTH slots.", "Dispositivo A/B - vbmeta se flasheará en AMBOS slots."),
    "slots_single": ("Single-slot device - flashing without --slot.", "Dispositivo de un solo slot - se flasheará sin --slot."),
    "pick_one": ("Several devices connected and none selected.", "Hay varios dispositivos conectados y ninguno seleccionado."),
    # --- flashing
    "step_vbmeta": ("Flashing {name} to vbmeta (required)", "Flasheando {name} en vbmeta (obligatorio)"),
    "vbmeta_fail": ("Flashing vbmeta failed - stopping on purpose so nothing else is touched (no wipe).",
                    "Falló el flasheo de vbmeta - se detiene a propósito para no tocar nada más (sin borrado)."),
    "opt_flash": ("Flashing {name} to {part} (optional)...", "Flasheando {name} en {part} (opcional)..."),
    "opt_absent": ("{part} not present on this device - skipped.", "{part} no existe en este dispositivo - omitida."),
    "opt_failed": ("{part} could not be flashed - skipped (non-fatal).", "No se pudo flashear {part} - omitida (no fatal)."),
    "step_boot": ("Flashing patched images", "Flasheando imágenes parcheadas"),
    "boot_flash": ("Flashing {file} to {part}...", "Flasheando {file} en {part}..."),
    "boot_fail": ("Failed to flash {part}. vbmeta is already flashed but data was NOT wiped. Retry manually: {cmd}",
                  "Falló el flasheo de {part}. vbmeta ya está flasheado pero NO se borraron datos. Reintenta a mano: {cmd}"),
    "init_boot_absent": ("This device does not report an init_boot partition - the flash will probably fail.",
                         "Este dispositivo no reporta partición init_boot - el flasheo probablemente fallará."),
    "same_file": ("boot and init_boot point to the same file.", "boot e init_boot apuntan al mismo archivo."),
    "step_wipe": ("Wiping data (metadata + userdata)", "Borrando datos (metadata + userdata)"),
    "meta_skip": ("metadata partition not present or not erasable - skipped.",
                  "La partición metadata no existe o no se puede borrar - omitida."),
    "wipe_fail": ("Wiping userdata reported an error - wipe manually from recovery if needed.",
                  "El borrado de userdata dio error - borra manualmente desde recovery si hace falta."),
    "step_reboot": ("Rebooting ({mode})", "Reiniciando ({mode})"),
    # --- summary
    "done_title": ("DONE", "LISTO"),
    "done_vbmeta": ("vbmeta flashed ({name}, flags={flags}).", "vbmeta flasheado ({name}, flags={flags})."),
    "done_boot": ("Patched images flashed - root should be active after reboot.",
                  "Imágenes parcheadas flasheadas - el root debería estar activo tras reiniciar."),
    "done_noboot": ("No patched boot flashed. To finish rooting: fastboot flash boot boot.img (init_boot.img on GKI devices).",
                    "No se flasheó boot parcheado. Para terminar el root: fastboot flash boot boot.img (init_boot.img en dispositivos GKI)."),
    "log_at": ("Log: {path}", "Registro: {path}"),
    # --- console menu
    "m_1": ("Create vbmeta (verification disabled)", "Crear vbmeta (verificación desactivada)"),
    "m_2": ("Create vbmeta with custom flags", "Crear vbmeta con flags personalizados"),
    "m_3": ("Patch an existing vbmeta (dump)", "Parchear un vbmeta existente (dump)"),
    "m_4": ("Show vbmeta information", "Ver información de un vbmeta"),
    "m_5": ("Create and flash via fastboot", "Crear y flashear por fastboot"),
    "m_6": ("Flash a vbmeta I already have", "Flashear un vbmeta que ya tengo"),
    "m_7": ("Export for Odin / Samsung (.tar)", "Exportar para Odin / Samsung (.tar)"),
    "m_0": ("Exit", "Salir"),
    "m_choose": ("\nChoose an option: ", "\nElige una opción: "),
    "m_invalid": ("Invalid option.", "Opción no válida."),
    "m_back": ("\nPress ENTER to return to the menu...", "\nPulsa ENTER para volver al menú..."),
    "a_path_patch": ("Path of the vbmeta to patch (drag the file here): ",
                     "Ruta del vbmeta a parchear (arrastra el archivo aquí): "),
    "a_path": ("Path of the vbmeta: ", "Ruta del vbmeta: "),
    "a_path_flash": ("Path of the vbmeta to flash: ", "Ruta del vbmeta a flashear: "),
    "a_flags_title": ("\n  What do you want to disable?", "\n  ¿Qué quieres desactivar?"),
    "a_flags_1": ("All verification              (flags=2)  [recommended]", "Toda la verificación        (flags=2)  [recomendado]"),
    "a_flags_2": ("Only dm-verity / hashtree     (flags=1)", "Solo dm-verity / hashtree   (flags=1)"),
    "a_flags_3": ("Both                          (flags=3)", "Ambos                       (flags=3)"),
    "a_flags_4": ("Nothing, normal vbmeta        (flags=0)", "Nada, vbmeta normal         (flags=0)"),
    "a_flags_prompt": ("  Option [1]: ", "  Opción [1]: "),
    # --- GUI
    "g_device": ("Device", "Dispositivo"),
    "g_browse": ("Browse...", "Examinar..."),
    "g_refresh": ("Refresh", "Actualizar"),
    "g_tab_flash": ("Flash", "Flashear"),
    "g_tab_tools": ("Tools", "Herramientas"),
    "g_vbmeta": ("vbmeta image", "Imagen vbmeta"),
    "g_src_new": ("Create a new one with these flags:", "Crear uno nuevo con estos flags:"),
    "g_src_existing": ("Use an existing vbmeta file (flashed as is):", "Usar un vbmeta existente (se flashea tal cual):"),
    "g_flag0": ("Normal verification (flags=0)", "Verificación normal (flags=0)"),
    "g_flag2": ("Disable verification (flags=2) - recommended", "Desactivar verificación (flags=2) - recomendado"),
    "g_flag1": ("Disable hashtree only (flags=1)", "Desactivar solo hashtree (flags=1)"),
    "g_flag3": ("Disable both (flags=3)", "Desactivar ambas (flags=3)"),
    "g_output": ("Output file:", "Archivo de salida:"),
    "g_patched": ("Patched images (optional)", "Imágenes parcheadas (opcional)"),
    "g_both_slots": ("Flash to both slots (default: current slot only)",
                     "Flashear en ambos slots (por defecto: solo el slot actual)"),
    "g_options": ("Options", "Opciones"),
    "g_wipe": ("Wipe data after flashing (metadata + userdata)", "Borrar datos tras flashear (metadata + userdata)"),
    "g_fbflags": ("Add fastboot --disable-verity --disable-verification", "Añadir --disable-verity --disable-verification de fastboot"),
    "g_dry": ("Dry run (print commands, do not execute)", "Simulacro (mostrar comandos, sin ejecutar)"),
    "g_after": ("When finished:", "Al terminar:"),
    "g_rb_system": ("Reboot to system", "Reiniciar al sistema"),
    "g_rb_bl": ("Reboot to bootloader", "Reiniciar al bootloader"),
    "g_rb_none": ("Stay in fastboot", "Quedarse en fastboot"),
    "g_btn_flash": ("Flash device", "Flashear dispositivo"),
    "g_btn_cancel": ("Cancel", "Cancelar"),
    "g_tin": ("Input vbmeta:", "vbmeta de entrada:"),
    "g_tout": ("Output (optional):", "Salida (opcional):"),
    "g_tflags": ("Flags for Create / Patch", "Flags para Crear / Parchear"),
    "g_btn_create": ("Create new", "Crear nuevo"),
    "g_btn_patch": ("Patch input flags", "Parchear flags"),
    "g_btn_info": ("Info", "Info"),
    "g_btn_odin": ("Export Odin .tar", "Exportar .tar Odin"),
    "g_confirm": ("Confirm destructive action", "Confirmar acción destructiva"),
    "g_need_device": ("Select a device first (connect it in fastboot mode and press Refresh).",
                      "Selecciona un dispositivo primero (conéctalo en modo fastboot y pulsa Actualizar)."),
    "g_need_fastboot": ("fastboot was not found - set its path in the Device box.",
                        "No se encontró fastboot - indica su ruta en el cuadro Dispositivo."),
    "g_need_output": ("Choose an output file.", "Elige un archivo de salida."),
    "g_need_vbmeta": ("Choose the existing vbmeta file to flash.", "Elige el archivo vbmeta existente a flashear."),
    "g_ready": ("Ready", "Listo"),
    "g_busy_close": ("An operation is running. Wait for it to finish before closing.",
                     "Hay una operación en curso. Espera a que termine antes de cerrar."),
    "g_finished": ("Finished", "Terminado"),
    "g_failed": ("Stopped - see the log", "Detenido - revisa el registro"),
    "tk_missing": ("GUI not available (tkinter missing or no display) - using the console. "
                   "Fedora: sudo dnf install python3-tkinter | Debian/Ubuntu: sudo apt install python3-tk",
                   "GUI no disponible (falta tkinter o no hay pantalla) - se usa la consola. "
                   "Fedora: sudo dnf install python3-tkinter | Debian/Ubuntu: sudo apt install python3-tk"),
}


def t(key: str, **kw) -> str:
    text = _T[key][1 if LANG == "es" else 0]
    return text.format(**kw) if kw else text


class ToolError(Exception):
    """Controlled error: shown to the user without a traceback."""


# ------------------------------------------------------------------
# AVB core (pure Python)
# ------------------------------------------------------------------
AVB_MAGIC = b"AVB0"
HEADER_FMT = ">4s2L2QL11QLL47sx80x"  # AvbVBMetaImageHeader, big-endian
HEADER_SIZE = struct.calcsize(HEADER_FMT)  # 256
FLAGS_OFFSET = struct.calcsize(">4s2L2QL11Q")  # 120
HEADER_FIELDS = (
    "magic", "ver_major", "ver_minor", "auth_size", "aux_size", "algorithm",
    "hash_offset", "hash_size", "sig_offset", "sig_size",
    "pk_offset", "pk_size", "pkm_offset", "pkm_size",
    "desc_offset", "desc_size", "rollback_index", "flags",
    "rollback_location", "release",
)
ALGORITHMS = {1: "SHA256_RSA2048", 2: "SHA256_RSA4096", 3: "SHA256_RSA8192",
              4: "SHA512_RSA2048", 5: "SHA512_RSA4096", 6: "SHA512_RSA8192"}
FLAG_NAMES = {1: "HASHTREE_DISABLED", 2: "VERIFICATION_DISABLED"}
RELEASE_STRING = b"vbmeta-patcher-easy"


def flags_text(flags: int) -> str:
    if flags == 0:
        return t("flags_none")
    names = [n for bit, n in FLAG_NAMES.items() if flags & bit]
    extra = flags & ~sum(FLAG_NAMES)
    if extra:
        names.append(t("flags_unknown", extra=f"{extra:X}"))
    return " | ".join(names)


def build_vbmeta(flags: int = 2, padding: int = DEFAULT_PADDING, release: bytes = RELEASE_STRING) -> bytes:
    """Unsigned vbmeta (algorithm NONE, no descriptors).
    Equivalent to: avbtool make_vbmeta_image --flags N --padding_size P"""
    if not 0 <= flags <= 3:
        raise ToolError(t("bad_flags"))
    if padding <= 0:
        raise ToolError(t("bad_padding"))
    header = struct.pack(HEADER_FMT, AVB_MAGIC, 1, 0, 0, 0, 0, *([0] * 11), flags, 0, release[:47])
    return header + b"\0" * (-len(header) % padding)


def parse_header(data: bytes) -> dict:
    if len(data) < HEADER_SIZE:
        raise ToolError(t("too_small"))
    if data[:4] != AVB_MAGIC:
        raise ToolError(t("bad_magic"))
    hdr = dict(zip(HEADER_FIELDS, struct.unpack(HEADER_FMT, data[:HEADER_SIZE])))
    hdr["release"] = hdr["release"].split(b"\0")[0].decode("ascii", "replace")
    return hdr


def patch_flags(data: bytes, flags: int) -> bytes:
    """Change only the 4-byte flags field of an existing vbmeta."""
    if not 0 <= flags <= 3:
        raise ToolError(t("bad_flags"))
    parse_header(data)
    buf = bytearray(data)
    struct.pack_into(">L", buf, FLAGS_OFFSET, flags)
    return bytes(buf)


def read_file(path: Path) -> bytes:
    if not path or not Path(path).is_file():
        raise ToolError(t("file_missing", path=path or "(?)"))
    return Path(path).read_bytes()


def write_file(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


# ------------------------------------------------------------------
# Logging
# ------------------------------------------------------------------
class Color:
    RED = GREEN = YELLOW = CYAN = DIM = RESET = ""


def enable_colors() -> None:
    """Best-effort ANSI color support. Never raises."""
    try:
        if os.name == "nt":
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.GetStdHandle(-11)
            mode = ctypes.c_uint32()
            if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
                return
            kernel32.SetConsoleMode(handle, mode.value | 0x0004)
        elif not sys.stdout.isatty():
            return
        Color.RED, Color.GREEN, Color.YELLOW, Color.CYAN, Color.DIM, Color.RESET = (
            "\033[91m", "\033[92m", "\033[93m", "\033[96m", "\033[90m", "\033[0m")
    except Exception:
        pass


def console_sink(level: str, msg: str) -> None:
    c = Color
    prefix = {"ok": f"{c.GREEN}[OK]{c.RESET} ", "success": f"{c.GREEN}[SUCCESS]{c.RESET} ",
              "info": f"{c.CYAN}[INFO]{c.RESET} ", "warn": f"{c.YELLOW}[WARN]{c.RESET} ",
              "error": f"{c.RED}[ERROR]{c.RESET} ", "cmd": f"{c.DIM}$ ", "plain": "    "}.get(level, "")
    suffix = c.RESET if level == "cmd" else ""
    print(f"{prefix}{msg}{suffix}")


class Log:
    """Callable log(level, msg): forwards to a UI sink and to a log file."""

    def __init__(self, sink, path: Path | None = None):
        self.sink = sink
        self.path = path
        self._lock = threading.Lock()
        if path:
            try:
                if path.exists() and path.stat().st_size > 512 * 1024:
                    path.unlink()
            except OSError:
                pass

    def __call__(self, level: str, msg: str) -> None:
        self.sink(level, msg)
        if self.path:
            try:
                with self._lock, open(self.path, "a", encoding="utf-8") as fh:
                    fh.write(f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S} [{level}] {msg}\n")
            except OSError:
                pass


# ------------------------------------------------------------------
# Actions without a device (shared by CLI, menu and GUI)
# ------------------------------------------------------------------
def do_create(flags: int, out: Path, padding: int, log) -> Path:
    data = build_vbmeta(flags, padding)
    try:
        write_file(out, data)
        check = parse_header(read_file(out))
        if check["flags"] != flags or check["algorithm"] != 0:
            raise ToolError("read-back mismatch")
    except OSError as exc:
        raise ToolError(t("file_err", err=exc)) from exc
    log("success", t("created", name=out.name, size=len(data), flags=flags, text=flags_text(flags)))
    return out


def do_patch(src: Path, flags: int, out: Path | None, log) -> Path:
    data = read_file(src)
    hdr = parse_header(data)
    if out is None:
        out = src.with_name(src.stem + "_patched" + (src.suffix or ".img"))
    try:
        if out.resolve() == src.resolve():
            bak = src.with_name(src.name + ".bak")
            shutil.copy2(src, bak)
            log("info", t("p_backup", path=bak))
        if hdr["algorithm"] != 0:
            log("warn", t("p_signed"))
        if hdr["flags"] == flags:
            log("info", t("p_same"))
        write_file(out, patch_flags(data, flags))
    except OSError as exc:
        raise ToolError(t("file_err", err=exc)) from exc
    log("success", t("p_done", name=out.name, old=hdr["flags"], new=flags, text=flags_text(flags)))
    return out


def header_lines(hdr: dict, size: int) -> list[str]:
    algo = t("algo_none") if hdr["algorithm"] == 0 else ALGORITHMS.get(hdr["algorithm"], str(hdr["algorithm"]))
    rows = (
        (t("i_libavb"), f"{hdr['ver_major']}.{hdr['ver_minor']}"),
        (t("i_release"), hdr["release"] or t("i_empty")),
        (t("i_algo"), algo),
        (t("i_flags"), f"{hdr['flags']}  ->  {flags_text(hdr['flags'])}"),
        (t("i_rollback"), str(hdr["rollback_index"])),
        (t("i_auth"), t("i_bytes", n=hdr["auth_size"])),
        (t("i_aux"), t("i_bytes", n=hdr["aux_size"])),
        (t("i_desc"), t("i_bytes", n=hdr["desc_size"])),
        (t("i_size"), t("i_bytes", n=size)),
    )
    return [f"{label:<26}: {value}" for label, value in rows]


def do_info(path: Path, log) -> dict:
    data = read_file(path)
    hdr = parse_header(data)
    log("info", str(path))
    for line in header_lines(hdr, len(data)):
        log("plain", line)
    needed = HEADER_SIZE + hdr["auth_size"] + hdr["aux_size"]
    if len(data) < needed:
        log("warn", t("i_trunc", n=needed))
    return hdr


def do_odin(img: Path, out: Path | None, log) -> Path:
    parse_header(read_file(img))
    if out is None:
        out = img.with_suffix(".tar")
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        with tarfile.open(out, "w", format=tarfile.USTAR_FORMAT) as tar:
            tar.add(img, arcname="vbmeta.img")
    except (OSError, tarfile.TarError) as exc:
        raise ToolError(t("file_err", err=exc)) from exc
    log("success", t("odin_done", name=out.name))
    return out


# ------------------------------------------------------------------
# fastboot wrapper
# ------------------------------------------------------------------
class FastbootError(Exception):
    pass


@dataclass
class DeviceInfo:
    serial: str = ""
    product: str = "?"
    unlocked: bool | None = None
    slot_count: int = 0
    current_slot: str = ""
    partitions: set = field(default_factory=set)

    @property
    def is_ab(self) -> bool:
        return self.slot_count >= 2


_VAR_RE = re.compile(r"^(?P<k>[^\s:]+(?::[^\s:]+)*):\s+(?P<v>.*)$")


def find_fastboot(custom: str | None = None) -> str | None:
    names = ["fastboot.exe"] if os.name == "nt" else ["fastboot"]
    if custom:
        p = Path(custom).expanduser()
        if p.is_dir():
            for n in names:
                if (p / n).is_file():
                    return str(p / n)
            return None
        return str(p) if p.is_file() else None
    for d in (BASE_DIR, BASE_DIR / "platform-tools", Path.cwd(), Path.cwd() / "platform-tools"):
        for n in names:
            f = d / n
            if f.is_file() and os.access(f, os.X_OK):
                return str(f)
    return shutil.which("fastboot")


def find_image(name: str) -> Path | None:
    """Look for boot.img / init_boot.img in the current folder, then next to the script."""
    for base in (Path.cwd(), BASE_DIR):
        cand = base / name
        if cand.is_file():
            return cand
    return None


class Fastboot:
    def __init__(self, exe: str, serial: str | None = None, dry_run: bool = False,
                 log=None, hide_window: bool = False):
        self.exe = exe
        self.serial = serial
        self.dry_run = dry_run
        self.log = log or (lambda level, msg: None)
        self.hide_window = hide_window

    def run(self, *args: str, mutating: bool = False, quiet: bool = False) -> tuple[int, str]:
        argv = [self.exe] + (["-s", self.serial] if self.serial else []) + list(args)
        shown = subprocess.list2cmdline(argv) if os.name == "nt" else shlex.join(argv)
        if mutating and self.dry_run:
            self.log("cmd", "[dry-run] " + shown)
            return 0, ""
        if not quiet:
            self.log("cmd", shown)
        flags = subprocess.CREATE_NO_WINDOW if (os.name == "nt" and self.hide_window) else 0
        try:
            proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    text=True, encoding="utf-8", errors="replace",
                                    creationflags=flags)
        except OSError as exc:
            raise FastbootError(t("cmd_missing", exe=self.exe, err=exc)) from exc
        lines = []
        for raw in proc.stdout:
            line = raw.rstrip()
            if line:
                lines.append(line)
                if not quiet:
                    self.log("plain", line)
        return proc.wait(), "\n".join(lines)

    def list_devices(self) -> list[tuple[str, str]]:
        _, out = self.run("devices", quiet=True)
        devices = []
        for line in out.splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[1].lower().startswith("fastboot"):
                devices.append((parts[0], parts[1]))
        return devices

    def getvar(self, name: str) -> str | None:
        _, out = self.run("getvar", name, quiet=True)
        m = re.search(rf"^(?:\(bootloader\)\s*)?{re.escape(name)}:\s*(.+?)\s*$", out, re.M)
        return m.group(1) if m else None

    def device_info(self) -> DeviceInfo:
        _, out = self.run("getvar", "all", quiet=True)
        allv: dict[str, str] = {}
        for line in out.splitlines():
            line = re.sub(r"^\(bootloader\)\s*", "", line).strip()
            m = _VAR_RE.match(line)
            if m:
                allv.setdefault(m["k"], m["v"].strip())

        def pick(name: str) -> str | None:
            value = allv.get(name)
            return value if value is not None else self.getvar(name)

        info = DeviceInfo(serial=self.serial or "")
        info.product = pick("product") or "?"
        unlocked = (pick("unlocked") or "").lower()
        info.unlocked = (True if unlocked in ("yes", "true", "1")
                         else False if unlocked in ("no", "false", "0") else None)
        try:
            info.slot_count = int(pick("slot-count") or 0)
        except ValueError:
            info.slot_count = 0
        info.current_slot = (pick("current-slot") or "").strip("_")
        for key in allv:
            if key.startswith(("partition-size:", "partition-type:")):
                info.partitions.add(re.sub(r"_[ab]$", "", key.split(":", 1)[1]))
        return info


def describe_info(info: DeviceInfo) -> str:
    unlocked = {True: t("unlocked_yes"), False: t("unlocked_no"), None: t("unlocked_unk")}[info.unlocked]
    slots = f"A/B ({info.current_slot or '?'})" if info.is_ab else "1"
    return t("info_line", product=info.product, unlocked=unlocked, slots=slots)


# ------------------------------------------------------------------
# Flash workflow (shared by CLI, menu and GUI)
# ------------------------------------------------------------------
@dataclass
class Options:
    fastboot: str = ""
    serial: str | None = None
    vbmeta_in: Path | None = None  # existing image to flash as is; None -> create one
    out_path: Path = DEFAULT_OUT  # where a created image is written
    flags: int = 2
    padding: int = DEFAULT_PADDING
    boot: Path | None = None
    init_boot: Path | None = None
    boot_all_slots: bool = False
    wipe: bool = False
    reboot: str = "system"  # system | bootloader | none
    fastboot_flags: bool = False
    dry_run: bool = False
    hide_window: bool = False


def image_flags(o: Options) -> int | None:
    if o.vbmeta_in:
        try:
            return parse_header(read_file(o.vbmeta_in))["flags"]
        except (ToolError, OSError):
            return None
    return o.flags


def warning_lines(o: Options, info: DeviceInfo) -> list[str]:
    flags = image_flags(o)
    name = (o.vbmeta_in or o.out_path).name
    lines = [t("w_vbmeta", name=name, flags="?" if flags is None else flags,
               text="?" if flags is None else flags_text(flags))]
    if o.fastboot_flags:
        lines.append(t("w_fbflags"))
    if o.wipe:
        lines.append(t("w_wipe"))
    names = ", ".join(p.name for p in (o.boot, o.init_boot) if p)
    if names:
        lines.append(t("w_boot", names=names))
    lines.append(t("w_target", serial=info.serial or o.serial or "?", product=info.product))
    if info.unlocked is False:
        lines.append(t("w_locked"))
    if o.dry_run:
        lines.append(t("w_dry"))
    lines.append(t("w_backup"))
    return lines


class Cancelled(Exception):
    pass


class Flasher:
    def __init__(self, opts: Options, log, info: DeviceInfo | None = None,
                 cancel: threading.Event | None = None, progress=None):
        self.o = opts
        self.log = log
        self.info = info
        self.cancel = cancel or threading.Event()
        self.progress = progress or (lambda done, total, label: None)
        self.fb: Fastboot | None = None
        self.slot_arg: list[str] = []
        self.image: Path = opts.vbmeta_in or opts.out_path
        self.image_flags_used = opts.flags
        self.total = (2 + (1 if (opts.boot or opts.init_boot) else 0)
                      + (1 if opts.wipe else 0) + (1 if opts.reboot != "none" else 0))
        self.n = 0

    def _check_cancel(self) -> None:
        if self.cancel.is_set():
            raise Cancelled()

    def _step(self, label: str) -> None:
        self._check_cancel()
        self.progress(self.n, self.total, label)
        self.n += 1
        self.log("step", f"[{self.n}/{self.total}] {label}")

    def run(self) -> bool:
        o = self.o
        try:
            if o.dry_run:
                self.log("warn", t("dry_note"))
            self._validate()
            self._prepare_image()
            self._prepare_device()
            self._flash_vbmeta()
            if o.boot or o.init_boot:
                self._flash_boot()
            if o.wipe:
                self._wipe()
            if o.reboot != "none":
                self._reboot()
            self.progress(self.total, self.total, "")
            self._summary()
            return True
        except Cancelled:
            self.log("warn", t("cancelled"))
            return False
        except (ToolError, FastbootError) as exc:
            self.log("error", str(exc))
            return False
        finally:
            self.log("info", t("log_at", path=LOG_FILE))

    def _validate(self) -> None:
        o = self.o
        for path in (o.boot, o.init_boot):
            if path and not path.is_file():
                raise ToolError(t("file_missing", path=path))
        if o.boot and o.init_boot and o.boot.resolve() == o.init_boot.resolve():
            raise ToolError(t("same_file"))
        if o.vbmeta_in:
            parse_header(read_file(o.vbmeta_in))

    def _prepare_image(self) -> None:
        o = self.o
        if o.vbmeta_in:
            self._step(t("step_use", name=o.vbmeta_in.name))
            hdr = parse_header(read_file(o.vbmeta_in))
            self.image, self.image_flags_used = o.vbmeta_in, hdr["flags"]
            self.log("ok", t("using_flags", flags=hdr["flags"], text=flags_text(hdr["flags"])))
        else:
            self._step(t("step_build", name=o.out_path.name, flags=o.flags, desc=flags_text(o.flags)))
            self.image = do_create(o.flags, o.out_path, o.padding, self.log)
            self.image_flags_used = o.flags

    def _prepare_device(self) -> None:
        o = self.o
        serial = o.serial
        if not serial:
            devices = Fastboot(o.fastboot, hide_window=o.hide_window).list_devices()
            if not devices:
                raise ToolError(t("no_device"))
            if len(devices) > 1:
                raise ToolError(t("pick_one"))
            serial = devices[0][0]
        self.fb = Fastboot(o.fastboot, serial, o.dry_run, self.log, o.hide_window)
        if self.info is None:
            self.info = self.fb.device_info()
        self.log("info", describe_info(self.info))
        if self.info.is_ab:
            self.slot_arg = ["--slot", "all"]
            self.log("info", t("slots_ab"))
        else:
            self.log("info", t("slots_single"))

    def _flash_vbmeta(self) -> None:
        assert self.fb is not None
        img = self.image
        extra = ["--disable-verity", "--disable-verification"] if self.o.fastboot_flags else []
        self._step(t("step_vbmeta", name=img.name))
        rc, _ = self.fb.run(*extra, *self.slot_arg, "flash", "vbmeta", str(img), mutating=True)
        if rc != 0:
            raise ToolError(t("vbmeta_fail"))
        known = self.info.partitions if self.info else set()
        for part in OPTIONAL_VBMETA:
            self._check_cancel()
            self.log("info", t("opt_flash", name=img.name, part=part))
            rc, _ = self.fb.run(*extra, *self.slot_arg, "flash", part, str(img), mutating=True)
            if rc != 0:
                self.log("info", t("opt_absent", part=part) if (known and part not in known)
                         else t("opt_failed", part=part))

    def _flash_boot(self) -> None:
        assert self.fb is not None
        o = self.o
        self._step(t("step_boot"))
        slot = self.slot_arg if o.boot_all_slots else []
        jobs = [(p, f) for p, f in (("boot", o.boot), ("init_boot", o.init_boot)) if f]
        for part, path in jobs:
            self._check_cancel()
            if part == "init_boot" and self.info and self.info.partitions and "init_boot" not in self.info.partitions:
                self.log("warn", t("init_boot_absent"))
            self.log("info", t("boot_flash", file=path.name, part=part))
            rc, _ = self.fb.run(*slot, "flash", part, str(path), mutating=True)
            if rc != 0:
                raise ToolError(t("boot_fail", part=part, cmd=f"fastboot flash {part} {path.name}"))

    def _wipe(self) -> None:
        assert self.fb is not None
        self._step(t("step_wipe"))
        rc, _ = self.fb.run("erase", "metadata", mutating=True)
        if rc != 0:
            rc, _ = self.fb.run("format:ext4", "metadata", mutating=True)
            if rc != 0:
                self.log("info", t("meta_skip"))
        rc, _ = self.fb.run("-w", mutating=True)
        if rc != 0:
            rc, _ = self.fb.run("erase", "userdata", mutating=True)
            if rc != 0:
                self.log("warn", t("wipe_fail"))

    def _reboot(self) -> None:
        assert self.fb is not None
        mode = self.o.reboot
        self._step(t("step_reboot", mode=mode))
        self.fb.run("reboot", *([] if mode == "system" else ["bootloader"]), mutating=True)

    def _summary(self) -> None:
        o = self.o
        self.log("step", "=" * 55)
        self.log("success", t("done_title"))
        self.log("info", t("done_vbmeta", name=self.image.name, flags=self.image_flags_used))
        self.log("info", t("done_boot") if (o.boot or o.init_boot) else t("done_noboot"))


# ------------------------------------------------------------------
# Console: prompts, flash flow, menu
# ------------------------------------------------------------------
def cli_ask(prompt: str) -> str | None:
    try:
        return input(prompt).strip()
    except (KeyboardInterrupt, EOFError):
        print()
        return None


def ask_yes(prompt: str) -> bool:
    return (cli_ask(prompt) or "").upper() in ("YES", "SI", "SÍ")


def ask_path(prompt: str) -> Path | None:
    raw = cli_ask(prompt)
    if not raw:
        return None
    return Path(raw.strip('"').strip("'")).expanduser()


def ask_flags(default: int = 2) -> int:
    print(t("a_flags_title"))
    for i in range(1, 5):
        print(f"   {i}) {t(f'a_flags_{i}')}")
    choice = cli_ask(t("a_flags_prompt"))
    return {"": 2, "1": 2, "2": 1, "3": 3, "4": 0}.get(choice if choice is not None else "", default)


def cli_pick_device(fb: Fastboot, serial: str | None, assume_yes: bool, log) -> str | None:
    log("info", t("waiting"))
    waited, hinted = 0.0, False
    while True:
        devices = fb.list_devices()
        if serial:
            devices = [d for d in devices if d[0] == serial]
        if devices:
            break
        time.sleep(1.5)
        waited += 1.5
        if waited >= 9 and not hinted:
            log("warn", t("no_device_hint"))
            hinted = True
    if len(devices) == 1:
        log("ok", t("device_found", serial=devices[0][0]))
        return devices[0][0]
    if assume_yes or not sys.stdin.isatty():
        log("error", t("multi_need_serial"))
        return None
    log("warn", t("multi_device"))
    for i, (s, mode) in enumerate(devices, 1):
        print(f"  {i}) {s} ({mode})")
    answer = cli_ask(t("pick_device"))
    if answer and answer.isdigit() and 1 <= int(answer) <= len(devices):
        return devices[int(answer) - 1][0]
    return None


def flash_cli(o: Options, fastboot_arg: str | None, assume_yes: bool, ask_extras: bool) -> int:
    log = Log(console_sink, LOG_FILE)
    exe = find_fastboot(fastboot_arg)
    if not exe:
        log("error", t("fb_missing"))
        return 1
    o.fastboot = exe
    log("ok", t("fb_found", path=exe))
    try:
        if o.vbmeta_in:
            parse_header(read_file(o.vbmeta_in))
        for p in (o.boot, o.init_boot):
            if p and not p.is_file():
                raise ToolError(t("file_missing", path=p))
        serial = cli_pick_device(Fastboot(exe, None, False, log), o.serial, assume_yes, log)
        if not serial:
            print("\n" + t("aborted"))
            return 1
        o.serial = serial
        info = Fastboot(exe, serial, False, log).device_info()
    except KeyboardInterrupt:
        print("\n" + t("aborted"))
        return 1
    except (ToolError, FastbootError) as exc:
        log("error", str(exc))
        return 1
    log("info", describe_info(info))

    if ask_extras and not assume_yes and sys.stdin.isatty():
        if not o.wipe:
            o.wipe = ask_yes(t("ask_wipe"))
        for name, attr in BOOT_NAMES:
            found = find_image(name)
            if found and getattr(o, attr.replace("init_boot", "init_boot")) is None:
                if ask_yes(t("ask_found_img", name=name)):
                    setattr(o, attr, found)

    print("\n" + "=" * 55 + f"\n  {t('warn_title')}\n" + "=" * 55)
    for line in warning_lines(o, info):
        print(f"  - {line}")
    print("=" * 55)
    if not assume_yes and not ask_yes(t("ask_yes")):
        print("\n" + t("aborted"))
        return 1
    print()
    try:
        return 0 if Flasher(o, log, info).run() else 1
    except KeyboardInterrupt:
        print("\n" + t("cancelled"))
        return 130


def run_menu() -> int:
    log = Log(console_sink, LOG_FILE)
    while True:
        print("=" * 55)
        print(f"  {t('app_title')}  v{VERSION}")
        print("=" * 55)
        for key in "1234567":
            print(f"  {key}) {t('m_' + key)}")
        print(f"  0) {t('m_0')}")
        choice = cli_ask(t("m_choose"))
        if choice is None or choice == "0":
            return 0
        print()
        try:
            if choice == "1":
                do_create(2, DEFAULT_OUT, DEFAULT_PADDING, log)
            elif choice == "2":
                flags = ask_flags()
                do_create(flags, BASE_DIR / f"vbmeta_flags{flags}.img", DEFAULT_PADDING, log)
            elif choice == "3":
                src = ask_path(t("a_path_patch"))
                if src:
                    do_patch(src, ask_flags(), None, log)
            elif choice == "4":
                src = ask_path(t("a_path"))
                if src:
                    do_info(src, log)
            elif choice == "5":
                flags = ask_flags()
                flash_cli(Options(flags=flags, out_path=BASE_DIR / f"vbmeta_flags{flags}.img"),
                          None, False, True)
            elif choice == "6":
                src = ask_path(t("a_path_flash"))
                if src:
                    flash_cli(Options(vbmeta_in=src, fastboot_flags=ask_yes(t("ask_fbflags"))),
                              None, False, True)
            elif choice == "7":
                src = ask_path(t("a_path"))
                if src:
                    do_odin(src, None, log)
            else:
                log("warn", t("m_invalid"))
        except (ToolError, FastbootError) as exc:
            log("error", str(exc))
        except OSError as exc:
            log("error", t("file_err", err=exc))
        except KeyboardInterrupt:
            print("\n" + t("cancelled"))
        if cli_ask(t("m_back")) is None:
            return 0
        print()


# ------------------------------------------------------------------
# CLI parser
# ------------------------------------------------------------------
def flag_value(text: str) -> int:
    value = int(text)
    if not 0 <= value <= 3:
        raise argparse.ArgumentTypeError("flags must be 0, 1, 2 or 3")
    return value


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="vbmeta-patcher-easy",
        description=f"VBMeta Patcher Easy v{VERSION} (Apache-2.0). Run without arguments for the GUI.")
    p.add_argument("--lang", choices=("en", "es"), help="interface language (default: auto)")
    sub = p.add_subparsers(dest="cmd")

    def new(name, help_):
        sp = sub.add_parser(name, help=help_)
        sp.add_argument("--lang", choices=("en", "es"), default=argparse.SUPPRESS, help=argparse.SUPPRESS)
        return sp

    new("gui", "open the graphical interface")
    new("menu", "open the interactive console menu")

    c = new("create", "create a new unsigned vbmeta")
    c.add_argument("--flags", type=flag_value, default=2)
    c.add_argument("--padding", type=int, default=DEFAULT_PADDING)
    c.add_argument("-o", "--output", default=str(DEFAULT_OUT))

    pt = new("patch", "change the flags of an existing vbmeta")
    pt.add_argument("input")
    pt.add_argument("--flags", type=flag_value, default=2)
    pt.add_argument("-o", "--output")

    i = new("info", "show the header of a vbmeta")
    i.add_argument("input")

    f = new("flash", "flash over fastboot")
    f.add_argument("input", nargs="?", help="vbmeta to flash as is (if omitted, a new one is created)")
    f.add_argument("--flags", type=flag_value, default=2, help="flags when creating a new one")
    f.add_argument("-o", "--output", default=str(DEFAULT_OUT), help="where a newly created vbmeta is written")
    f.add_argument("--wipe", action="store_true", help="erase metadata and wipe userdata (after flashing)")
    f.add_argument("--boot", action="append", metavar="FILE",
                   help="patched boot/init_boot image (repeatable; init_boot* names go to init_boot)")
    f.add_argument("--init-boot", metavar="FILE", help="patched init_boot.img (GKI devices)")
    f.add_argument("--boot-all-slots", action="store_true", help="flash boot/init_boot to both A/B slots")
    f.add_argument("-s", "--serial", help="target device serial")
    f.add_argument("--fastboot", metavar="PATH", help="fastboot executable or its folder")
    f.add_argument("--reboot", choices=("system", "bootloader", "none"), help="at the end (default: system)")
    f.add_argument("--no-reboot", action="store_true", help="same as --reboot none")
    f.add_argument("--fastboot-flags", action="store_true",
                   help="add --disable-verity --disable-verification to fastboot")
    f.add_argument("--dry-run", action="store_true", help="print the fastboot commands without running them")
    f.add_argument("-y", "--yes", action="store_true", help="skip confirmation prompts")

    o = new("odin", "pack a vbmeta.img into a .tar for Odin")
    o.add_argument("input")
    o.add_argument("-o", "--output")
    return p


def options_from_args(args) -> Options:
    boot, init_boot = None, Path(args.init_boot).expanduser() if args.init_boot else None
    for raw in args.boot or []:
        path = Path(raw).expanduser()
        if path.name.lower().startswith("init_boot"):
            init_boot = path
        else:
            boot = path
    return Options(
        serial=args.serial,
        vbmeta_in=Path(args.input).expanduser() if args.input else None,
        out_path=Path(args.output).expanduser(),
        flags=args.flags,
        boot=boot,
        init_boot=init_boot,
        boot_all_slots=args.boot_all_slots,
        wipe=args.wipe,
        reboot="none" if args.no_reboot else (args.reboot or "system"),
        fastboot_flags=args.fastboot_flags,
        dry_run=args.dry_run,
    )


# ------------------------------------------------------------------
# GUI
# ------------------------------------------------------------------
FLAG_CHOICES = ((2, "g_flag2"), (1, "g_flag1"), (3, "g_flag3"), (0, "g_flag0"))


class App:
    REBOOT = (("system", "g_rb_system"), ("bootloader", "g_rb_bl"), ("none", "g_rb_none"))
    TAGS = {"ok": "#1a7f37", "success": "#1a7f37", "info": "#0969da", "warn": "#b35900",
            "error": "#cf222e", "cmd": "#6e7781", "plain": "#24292f", "step": "#24292f"}
    PREFIX = {"ok": "[OK] ", "success": "[SUCCESS] ", "info": "[INFO] ", "warn": "[WARN] ",
              "error": "[ERROR] ", "cmd": "$ ", "plain": "    ", "step": ""}

    def __init__(self, root):
        self.root = root
        self.q: queue.Queue = queue.Queue()
        self.cancel = threading.Event()
        self.worker: threading.Thread | None = None
        self.info: DeviceInfo | None = None
        self.devices: list[tuple[str, str]] = []
        self.buttons: list = []
        self.log = Log(lambda level, msg: self.q.put(("log", level, msg)), LOG_FILE)

        root.title(f"{t('app_title')} {VERSION}")
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        win_w = min(820, max(540, sw - 40))
        win_h = min(840, max(420, sh - 90))
        root.geometry(f"{win_w}x{win_h}")
        root.minsize(480, 360)
        root.protocol("WM_DELETE_WINDOW", self._on_close)

        def img_default(name):
            found = find_image(name)
            return str(found) if found else ""

        self.v_fastboot = tk.StringVar(value=find_fastboot() or "")
        self.v_device = tk.StringVar()
        self.v_mode = tk.StringVar(value="new")  # new | existing
        self.v_flags = tk.IntVar(value=2)
        self.v_out = tk.StringVar(value=str(DEFAULT_OUT))
        self.v_existing = tk.StringVar(value="")
        self.v_boot = tk.StringVar(value=img_default("boot.img"))
        self.v_init = tk.StringVar(value=img_default("init_boot.img"))
        self.v_both = tk.BooleanVar(value=False)
        self.v_wipe = tk.BooleanVar(value=False)
        self.v_fbflags = tk.BooleanVar(value=False)
        self.v_dry = tk.BooleanVar(value=False)
        self.v_tin = tk.StringVar(value="")
        self.v_tout = tk.StringVar(value="")
        self.v_tflags = tk.IntVar(value=2)
        self.v_status = tk.StringVar(value=t("g_ready"))

        self._build_ui()
        self._pump()
        self.refresh_devices()

    # -- layout
    def _file_row(self, parent, row, label, var, save=False):
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky="w", pady=1)
        ttk.Entry(parent, textvariable=var).grid(row=row, column=1, sticky="ew", padx=6, pady=1)
        ttk.Button(parent, text=t("g_browse"), command=lambda: self._browse(var, save)).grid(row=row, column=2)

    def _build_ui(self):
        style = ttk.Style()
        if os.name != "nt" and "clam" in style.theme_names():
            style.theme_use("clam")

        # Contenedor principal con Canvas + Scrollbars
        outer = ttk.Frame(self.root)
        outer.pack(fill="both", expand=True)
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(0, weight=1)

        bg_color = style.lookup("TFrame", "background") or "#f0f0f0"
        self.canvas = tk.Canvas(outer, highlightthickness=0, background=bg_color)
        v_scroll = ttk.Scrollbar(outer, orient="vertical", command=self.canvas.yview)
        h_scroll = ttk.Scrollbar(outer, orient="horizontal", command=self.canvas.xview)
        self.canvas.configure(yscrollcommand=v_scroll.set, xscrollcommand=h_scroll.set)

        self.canvas.grid(row=0, column=0, sticky="nsew")
        v_scroll.grid(row=0, column=1, sticky="ns")
        h_scroll.grid(row=1, column=0, sticky="ew")

        main = ttk.Frame(self.canvas, padding=8)
        self._canvas_win = self.canvas.create_window((0, 0), window=main, anchor="nw")

        def _on_frame_configure(_event=None):
            self.canvas.configure(scrollregion=self.canvas.bbox("all"))

        def _on_canvas_configure(event):
            req_w = main.winfo_reqwidth()
            req_h = main.winfo_reqheight()
            self.canvas.itemconfigure(
                self._canvas_win,
                width=max(event.width, req_w),
                height=max(event.height, req_h),
            )

        main.bind("<Configure>", _on_frame_configure)
        self.canvas.bind("<Configure>", _on_canvas_configure)

        # Soporte de rueda del ratón (Windows/macOS y Linux X11)
        def _on_mousewheel(event):
            # Si el cursor está sobre el cuadro de log, deja que el log haga su propio scroll
            if event.widget == self.txt:
                return
            if getattr(event, "num", None) == 4:
                self.canvas.yview_scroll(-1, "units")
            elif getattr(event, "num", None) == 5:
                self.canvas.yview_scroll(1, "units")
            elif getattr(event, "delta", 0):
                self.canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")

        self.root.bind_all("<MouseWheel>", _on_mousewheel)
        self.root.bind_all("<Button-4>", _on_mousewheel)
        self.root.bind_all("<Button-5>", _on_mousewheel)

        main.columnconfigure(0, weight=1)
        main.rowconfigure(3, weight=1)

        # device (shared)
        f = ttk.LabelFrame(main, text=t("g_device"), padding=5)
        f.grid(row=0, column=0, sticky="ew", pady=2)
        f.columnconfigure(1, weight=1)
        ttk.Label(f, text="fastboot:").grid(row=0, column=0, sticky="w")
        ttk.Entry(f, textvariable=self.v_fastboot).grid(row=0, column=1, sticky="ew", padx=6)
        ttk.Button(f, text=t("g_browse"), command=self._browse_fastboot).grid(row=0, column=2)
        ttk.Label(f, text=t("g_device") + ":").grid(row=1, column=0, sticky="w", pady=(6, 0))
        self.cb_dev = ttk.Combobox(f, textvariable=self.v_device, state="readonly")
        self.cb_dev.grid(row=1, column=1, sticky="ew", padx=6, pady=(6, 0))
        self.cb_dev.bind("<<ComboboxSelected>>", lambda _e: self.load_info())
        ttk.Button(f, text=t("g_refresh"), command=self.refresh_devices).grid(row=1, column=2, pady=(6, 0))
        self.lbl_info = ttk.Label(f, text="", wraplength=680, justify="left")
        self.lbl_info.grid(row=2, column=0, columnspan=3, sticky="w", pady=(6, 0))

        # tabs
        nb = ttk.Notebook(main)
        nb.grid(row=1, column=0, sticky="ew", pady=2)
        self._build_flash_tab(nb)
        self._build_tools_tab(nb)

        self.pbar = ttk.Progressbar(main, mode="determinate", maximum=1, value=0)
        self.pbar.grid(row=2, column=0, sticky="ew", pady=(3, 0))

        # log
        self.txt = ScrolledText(main, height=8, state="disabled", wrap="word", font="TkFixedFont",
                                background="#ffffff", foreground="#24292f")
        self.txt.grid(row=3, column=0, sticky="nsew", pady=(6, 2))
        for tag, color in self.TAGS.items():
            self.txt.tag_configure(tag, foreground=color)
        bold = tkfont.Font(font="TkFixedFont")
        bold.configure(weight="bold")
        self._bold = bold
        self.txt.tag_configure("step", font=bold)
        self.txt.tag_configure("success", font=bold)
        ttk.Label(main, textvariable=self.v_status).grid(row=4, column=0, sticky="w")

    def _build_flash_tab(self, nb):
        tab = ttk.Frame(nb, padding=5)
        nb.add(tab, text=t("g_tab_flash"))
        tab.columnconfigure(0, weight=1)

        f = ttk.LabelFrame(tab, text=t("g_vbmeta"), padding=5)
        f.grid(row=0, column=0, sticky="ew", pady=2)
        f.columnconfigure(1, weight=1)
        ttk.Radiobutton(f, text=t("g_src_new"), value="new", variable=self.v_mode).grid(
            row=0, column=0, columnspan=3, sticky="w")
        for i, (val, key) in enumerate(FLAG_CHOICES):
            ttk.Radiobutton(f, text=t(key), value=val, variable=self.v_flags).grid(
                row=1 + i, column=0, columnspan=3, sticky="w", padx=(20, 0))
        self._file_row(f, 5, t("g_output"), self.v_out, save=True)
        ttk.Radiobutton(f, text=t("g_src_existing"), value="existing", variable=self.v_mode).grid(
            row=6, column=0, columnspan=3, sticky="w", pady=(4, 0))
        self._file_row(f, 7, "", self.v_existing)

        f = ttk.LabelFrame(tab, text=t("g_patched"), padding=5)
        f.grid(row=1, column=0, sticky="ew", pady=2)
        f.columnconfigure(1, weight=1)
        for i, (label, var) in enumerate((("boot.img:", self.v_boot), ("init_boot.img:", self.v_init))):
            self._file_row(f, i, label, var)
            ttk.Button(f, text="X", width=3, command=lambda v=var: v.set("")).grid(row=i, column=3, padx=(4, 0))
        ttk.Checkbutton(f, text=t("g_both_slots"), variable=self.v_both).grid(
            row=2, column=0, columnspan=4, sticky="w", pady=(2, 0))

        f = ttk.LabelFrame(tab, text=t("g_options"), padding=5)
        f.grid(row=2, column=0, sticky="ew", pady=2)
        ttk.Checkbutton(f, text=t("g_wipe"), variable=self.v_wipe).grid(row=0, column=0, columnspan=2, sticky="w")
        ttk.Checkbutton(f, text=t("g_fbflags"), variable=self.v_fbflags).grid(row=1, column=0, columnspan=2, sticky="w")
        ttk.Checkbutton(f, text=t("g_dry"), variable=self.v_dry).grid(row=2, column=0, columnspan=2, sticky="w")
        ttk.Label(f, text=t("g_after")).grid(row=3, column=0, sticky="w", pady=(3, 0))
        self.cb_reboot = ttk.Combobox(f, state="readonly", values=[t(k) for _, k in self.REBOOT], width=28)
        self.cb_reboot.current(0)
        self.cb_reboot.grid(row=3, column=1, sticky="w", padx=6, pady=(3, 0))

        bar = ttk.Frame(tab)
        bar.grid(row=3, column=0, sticky="w", pady=(4, 0))
        btn = ttk.Button(bar, text=t("g_btn_flash"), command=self.start)
        btn.grid(row=0, column=0, padx=(0, 6))
        self.buttons.append(btn)
        self.btn_cancel = ttk.Button(bar, text=t("g_btn_cancel"), command=self.cancel.set, state="disabled")
        self.btn_cancel.grid(row=0, column=1)

    def _build_tools_tab(self, nb):
        tab = ttk.Frame(nb, padding=8)
        nb.add(tab, text=t("g_tab_tools"))
        tab.columnconfigure(0, weight=1)
        f = ttk.Frame(tab)
        f.grid(row=0, column=0, sticky="ew")
        f.columnconfigure(1, weight=1)
        self._file_row(f, 0, t("g_tin"), self.v_tin)
        self._file_row(f, 1, t("g_tout"), self.v_tout, save=True)

        g = ttk.LabelFrame(tab, text=t("g_tflags"), padding=8)
        g.grid(row=1, column=0, sticky="ew", pady=8)
        for i, (val, key) in enumerate(FLAG_CHOICES):
            ttk.Radiobutton(g, text=t(key), value=val, variable=self.v_tflags).grid(row=i, column=0, sticky="w")

        bar = ttk.Frame(tab)
        bar.grid(row=2, column=0, sticky="w")
        for col, (key, fn) in enumerate((("g_btn_create", self.t_create), ("g_btn_patch", self.t_patch),
                                         ("g_btn_info", self.t_info), ("g_btn_odin", self.t_odin))):
            btn = ttk.Button(bar, text=t(key), command=lambda fn=fn: self._tool(fn))
            btn.grid(row=0, column=col, padx=(0, 6))
            self.buttons.append(btn)

    # -- helpers
    def _browse(self, var, save=False):
        path = (filedialog.asksaveasfilename(initialfile=Path(var.get()).name) if save
                else filedialog.askopenfilename())
        if path:
            var.set(path)

    def _browse_fastboot(self):
        path = filedialog.askopenfilename()
        if path:
            self.v_fastboot.set(path)
            self.refresh_devices()

    def _exe(self) -> str | None:
        return find_fastboot(self.v_fastboot.get().strip() or None)

    def _serial(self) -> str | None:
        idx = self.cb_dev.current()
        return self.devices[idx][0] if 0 <= idx < len(self.devices) else None

    def _set_busy(self, busy: bool):
        for b in self.buttons:
            b.configure(state="disabled" if busy else "normal")
        self.btn_cancel.configure(state="normal" if busy else "disabled")

    def _on_close(self):
        if self.worker and self.worker.is_alive():
            messagebox.showwarning(t("app_title"), t("g_busy_close"))
            return
        self.root.destroy()

    # -- tools tab actions (quick file operations, run on the Tk thread)
    def _tool(self, fn):
        try:
            fn()
        except (ToolError, OSError) as exc:
            self.log("error", str(exc))

    def _tin(self) -> Path:
        text = self.v_tin.get().strip()
        if not text:
            raise ToolError(t("need_input"))
        return Path(text).expanduser()

    def _tout(self) -> Path | None:
        text = self.v_tout.get().strip()
        return Path(text).expanduser() if text else None

    def t_create(self):
        do_create(int(self.v_tflags.get()), self._tout() or DEFAULT_OUT, DEFAULT_PADDING, self.log)

    def t_patch(self):
        do_patch(self._tin(), int(self.v_tflags.get()), self._tout(), self.log)

    def t_info(self):
        do_info(self._tin(), self.log)

    def t_odin(self):
        do_odin(self._tin(), self._tout(), self.log)

    # -- devices
    def refresh_devices(self):
        exe = self._exe()
        if not exe:
            self.lbl_info.configure(text=t("g_need_fastboot"))
            return

        def work():
            try:
                devices = Fastboot(exe, None, False, self.log, True).list_devices()
            except FastbootError as exc:
                self.log("error", str(exc))
                devices = []
            self.q.put(("devices", devices))

        threading.Thread(target=work, daemon=True).start()

    def _set_devices(self, devices):
        previous = self._serial()
        self.devices = devices
        self.cb_dev.configure(values=[f"{s} ({m})" for s, m in devices])
        if not devices:
            self.cb_dev.set("")
            self.info = None
            self.lbl_info.configure(text=t("no_device") + " " + t("no_device_hint"))
            return
        idx = next((i for i, d in enumerate(devices) if d[0] == previous), 0)
        self.cb_dev.current(idx)
        self.load_info()

    def load_info(self):
        exe, serial = self._exe(), self._serial()
        if not exe or not serial:
            return
        self.info = None
        self.lbl_info.configure(text=f"{serial} ...")

        def work():
            try:
                info = Fastboot(exe, serial, False, self.log, True).device_info()
            except FastbootError as exc:
                self.log("error", str(exc))
                return
            self.q.put(("info", serial, info))

        threading.Thread(target=work, daemon=True).start()

    def _set_info(self, serial, info):
        if serial == self._serial():
            self.info = info
            self.lbl_info.configure(text=f"{serial}  -  {describe_info(info)}")

    # -- flash
    def start(self):
        if self.worker and self.worker.is_alive():
            return
        boot, init = self.v_boot.get().strip(), self.v_init.get().strip()
        opts = Options(
            flags=int(self.v_flags.get()),
            boot=Path(boot).expanduser() if boot else None,
            init_boot=Path(init).expanduser() if init else None,
            boot_all_slots=self.v_both.get(),
            wipe=self.v_wipe.get(),
            fastboot_flags=self.v_fbflags.get(),
            reboot=self.REBOOT[max(self.cb_reboot.current(), 0)][0],
            dry_run=self.v_dry.get(),
            hide_window=True,
        )
        if self.v_mode.get() == "existing":
            text = self.v_existing.get().strip()
            if not text:
                messagebox.showerror(t("app_title"), t("g_need_vbmeta"))
                return
            opts.vbmeta_in = Path(text).expanduser()
            try:
                parse_header(read_file(opts.vbmeta_in))
            except (ToolError, OSError) as exc:
                messagebox.showerror(t("app_title"), str(exc))
                return
        else:
            out_text = self.v_out.get().strip()
            if not out_text:
                messagebox.showerror(t("app_title"), t("g_need_output"))
                return
            opts.out_path = Path(out_text).expanduser()

        exe, serial = self._exe(), self._serial()
        if not exe:
            messagebox.showerror(t("app_title"), t("g_need_fastboot"))
            return
        if not serial:
            messagebox.showerror(t("app_title"), t("g_need_device"))
            return
        opts.fastboot, opts.serial = exe, serial
        info = self.info if (self.info and self.info.serial == serial) else None
        shown = info or DeviceInfo(serial=serial)
        body = t("warn_title") + "\n\n" + "\n".join("- " + line for line in warning_lines(opts, shown))
        if not messagebox.askokcancel(t("g_confirm"), body, icon="warning", default="cancel"):
            return

        self.cancel.clear()
        self._set_busy(True)
        self.v_status.set("...")
        self.pbar.configure(value=0)

        def work():
            ok = Flasher(opts, self.log, info, self.cancel,
                         lambda d, n, label: self.q.put(("progress", d, n, label))).run()
            self.q.put(("done", ok))

        self.worker = threading.Thread(target=work, daemon=True)
        self.worker.start()

    # -- queue pump (runs on the Tk thread)
    def _append(self, level: str, msg: str):
        tag = level if level in self.TAGS else "plain"
        self.txt.configure(state="normal")
        self.txt.insert("end", self.PREFIX.get(level, "") + msg + "\n", tag)
        self.txt.see("end")
        self.txt.configure(state="disabled")

    def _pump(self):
        try:
            while True:
                item = self.q.get_nowait()
                kind = item[0]
                if kind == "log":
                    self._append(item[1], item[2])
                elif kind == "progress":
                    _, done, total, label = item
                    self.pbar.configure(maximum=max(total, 1), value=done)
                    if label:
                        self.v_status.set(label)
                elif kind == "devices":
                    self._set_devices(item[1])
                elif kind == "info":
                    self._set_info(item[1], item[2])
                elif kind == "done":
                    self._set_busy(False)
                    self.v_status.set(t("g_finished") if item[1] else t("g_failed"))
                    if item[1]:
                        self.pbar.configure(value=self.pbar["maximum"])
        except queue.Empty:
            pass
        self.root.after(80, self._pump)


def launch_gui() -> bool:
    if not HAVE_TK:
        return False
    try:
        if os.name == "nt":
            try:
                ctypes.windll.shcore.SetProcessDpiAwareness(1)
            except Exception:
                pass
        root = tk.Tk()
    except tk.TclError:
        return False
    App(root)
    root.mainloop()
    return True


# ------------------------------------------------------------------
# Entry point
# ------------------------------------------------------------------
def main(argv=None) -> int:
    global LANG, PAUSE_ON_EXIT
    args = build_parser().parse_args(argv)
    lang = getattr(args, "lang", None)
    if lang:
        LANG = lang
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except Exception:
            pass
    enable_colors()
    log = Log(console_sink, LOG_FILE)
    cmd = args.cmd
    try:
        if cmd in (None, "gui"):
            if launch_gui():
                return 0
            print(t("tk_missing"))
            if cmd == "gui":
                return 1
            PAUSE_ON_EXIT = len(sys.argv) == 1
            return run_menu()
        if cmd == "menu":
            PAUSE_ON_EXIT = len(sys.argv) == 2
            return run_menu()
        if cmd == "create":
            do_create(args.flags, Path(args.output).expanduser(), args.padding, log)
        elif cmd == "patch":
            do_patch(Path(args.input).expanduser(), args.flags,
                     Path(args.output).expanduser() if args.output else None, log)
        elif cmd == "info":
            do_info(Path(args.input).expanduser(), log)
        elif cmd == "odin":
            do_odin(Path(args.input).expanduser(),
                    Path(args.output).expanduser() if args.output else None, log)
        elif cmd == "flash":
            return flash_cli(options_from_args(args), args.fastboot, args.yes, False)
    except (ToolError, FastbootError) as exc:
        log("error", str(exc))
        return 1
    except OSError as exc:
        log("error", t("file_err", err=exc))
        return 1
    except KeyboardInterrupt:
        print("\n" + t("cancelled"))
        return 130
    return 0


if __name__ == "__main__":
    code = 1
    try:
        code = main()
    finally:
        # Keep the console open on Windows if launched by double-click (menu fallback).
        if os.name == "nt" and PAUSE_ON_EXIT:
            try:
                input("\nPress ENTER to exit...")
            except (KeyboardInterrupt, EOFError):
                pass
    sys.exit(code)
