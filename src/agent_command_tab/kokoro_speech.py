"""Speech with Kokoro, an open text-to-speech model, for voice notifications (voice_notifications).

Kokoro's two files (the model and its voices, 354 MB together) are too large for the app's
package, so they are downloaded from the kokoro-onnx project's GitHub release into the app's
settings folder (settings_store.KOKORO_FOLDER; download_kokoro_files), once voice notifications are turned on with a Kokoro
voice, and checked against SHA-256 fingerprints kept here. The model takes about 520 MB of memory
once loaded, so it isn't loaded into the app: each batch of announcements is spoken by a helper
process (this file run by the app's Python, main below) that loads it (0.4 s on an
Apple silicon Mac), speaks with afplay, and exits.

Only main imports kokoro_onnx, so the app itself never loads it.
"""

import hashlib
import importlib.util
import os
import subprocess
import sys
import tempfile
import wave

# Where the files go is settings_store.KOKORO_FOLDER: settings_store reads the voice names below, so this
# module doesn't import it.
KOKORO_RELEASE_URL = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0"
# (file name, size in bytes, SHA-256) of each file. The fingerprints are those of the files downloaded
# from the release on 2026-12-21 (GitHub lists none for this release); the sizes are the release's.
KOKORO_FILES = (
    ("kokoro-v1.0.onnx", 325532387, "7d5df8ecf7d4b1878015a32686053fd0eebe2bc377234608764cc0ef3636a6c5"),
    ("voices-v1.0.bin", 28214398, "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d"),
)
KOKORO_MODEL_FILE_NAME, KOKORO_VOICES_FILE_NAME = (file_name for file_name, _, _ in KOKORO_FILES)
# Kokoro's English voices: the first letter of a name is its accent (a: American, b: British), the second
# whether it is female (f) or male (m). af_heart is the one its makers rate highest.
KOKORO_ENGLISH_VOICE_NAMES = [
    "af_heart", "af_alloy", "af_aoede", "af_bella", "af_jessica", "af_kore", "af_nicole", "af_nova", "af_river", "af_sarah",
    "af_sky", "am_adam", "am_echo", "am_eric", "am_fenrir", "am_liam", "am_michael", "am_onyx", "am_puck", "am_santa",
    "bf_alice", "bf_emma", "bf_isabella", "bf_lily", "bm_daniel", "bm_fable", "bm_george", "bm_lewis"]
ACCENTS_BY_LETTER = {"a": "American", "b": "British"}
KOKORO_LANGUAGES_BY_ACCENT_LETTER = {"a": "en-us", "b": "en-gb"}
GENDERS_BY_LETTER = {"f": "female", "m": "male"}
BYTES_READ_AT_A_TIME = 1024 * 1024
SECONDS_BETWEEN_DOWNLOAD_PROGRESS_REPORTS = 0.5
AFPLAY_PATH = "/usr/bin/afplay"
CURL_PATH = "/usr/bin/curl"


def kokoro_is_installed():
    """Returns whether the kokoro-onnx package is installed, which it is only on Python 3.13 and
    earlier and macOS 13 and later (pyproject.toml); without it, the macOS voice speaks."""
    return importlib.util.find_spec("kokoro_onnx") is not None


def explain_why_kokoro_isnt_installed(python_version, macos_version):
    """Returns the settings window's note for a copy of the app installed without kokoro-onnx,
    which says why: the Python it runs on is too new, the Mac's macOS was too old when the app was
    installed, or neither (a Mac upgraded from macOS 12 since, which a reinstall gives Kokoro).

    Args:
        python_version: (major, minor) of the Python the app runs on.
        macos_version: The Mac's macOS version, as platform.mac_ver() gives it ("12.7.4").
    """
    if tuple(python_version) >= (3, 14):
        return (f"Kokoro's voices need Python 3.13 or earlier, and this copy of the app runs on Python "
                f"{python_version[0]}.{python_version[1]}, so the macOS voice speaks.")
    if int(macos_version.split(".")[0] or 0) < 13:
        return f"Kokoro's voices need macOS 13 or later, and this Mac runs macOS {macos_version}, so the macOS voice speaks."
    return ("Kokoro wasn't installed with this copy of the app (as on macOS 12 and earlier), so the macOS voice speaks. "
            "Reinstalling the app installs it.")


def name_kokoro_voice(voice_name):
    """Returns the name a voice goes by: "af_heart" gives "Heart"."""
    return voice_name[3:].capitalize()


def describe_kokoro_voice(voice_name):
    """Returns a voice's title in the settings: "af_heart" gives "Heart (American, female)"."""
    return f"{name_kokoro_voice(voice_name)} ({ACCENTS_BY_LETTER[voice_name[0]]}, {GENDERS_BY_LETTER[voice_name[1]]})"


def kokoro_files_are_downloaded(folder, kokoro_files=KOKORO_FILES):
    """Returns whether the Kokoro files ((file name, size, SHA-256) of each) are in the folder at
    their full size. A file is put there only once its fingerprint was checked
    (download_kokoro_files), so its size is enough to tell."""
    return all(os.path.isfile(os.path.join(folder, file_name)) and os.path.getsize(os.path.join(folder, file_name)) == size
               for file_name, size, _ in kokoro_files)


def compute_sha256_of_file(file_path):
    """Returns the SHA-256 of the file's contents, in hexadecimal."""
    fingerprint = hashlib.sha256()
    with open(file_path, "rb") as file:
        while chunk := file.read(BYTES_READ_AT_A_TIME):
            fingerprint.update(chunk)
    return fingerprint.hexdigest()


def download_kokoro_files(folder, report_progress, release_url=KOKORO_RELEASE_URL, kokoro_files=KOKORO_FILES):
    """Downloads the Kokoro files the folder lacks, each to a ".part" file that replaces it only
    once its size and SHA-256 match kokoro_files.

    The download is macOS's curl's, which trusts the certificates macOS trusts: Python's own
    (urllib) trusts only those of its OpenSSL, which python.org's Python has none of until its
    "Install Certificates" script is run, so it refused GitHub's ("certificate verify failed").

    Args:
        folder: Where the files go (settings_store.KOKORO_FOLDER).
        report_progress: Called with (bytes downloaded so far, bytes to download in all) about
            every SECONDS_BETWEEN_DOWNLOAD_PROGRESS_REPORTS while the download goes on.
        release_url: The URL the file names are appended to.
        kokoro_files: (file name, size, SHA-256) of each file.

    Raises:
        OSError: A download failed, or a file isn't the one expected (its ".part" file is deleted then).
    """
    os.makedirs(folder, exist_ok=True)
    files_to_download = [kokoro_file for kokoro_file in kokoro_files if not kokoro_files_are_downloaded(folder, [kokoro_file])]
    bytes_to_download = sum(size for _, size, _ in files_to_download)
    bytes_of_the_files_before = 0
    for file_name, size, sha256 in files_to_download:
        part_path = os.path.join(folder, file_name + ".part")
        try:
            curl_process = subprocess.Popen(
                [CURL_PATH, "--fail", "--location", "--silent", "--show-error", "--connect-timeout", "60",
                 "--speed-limit", "1000", "--speed-time", "60", "--output", part_path, f"{release_url}/{file_name}"],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            while True:
                try:
                    _, curl_errors = curl_process.communicate(timeout=SECONDS_BETWEEN_DOWNLOAD_PROGRESS_REPORTS)
                    break
                except subprocess.TimeoutExpired:
                    bytes_of_this_file = os.path.getsize(part_path) if os.path.exists(part_path) else 0
                    report_progress(bytes_of_the_files_before + bytes_of_this_file, bytes_to_download)
            if curl_process.returncode != 0:
                raise OSError(f"{file_name} couldn't be downloaded: {curl_errors.decode(errors='replace').strip()}")
            if os.path.getsize(part_path) != size or compute_sha256_of_file(part_path) != sha256:
                raise OSError(f"{file_name} isn't the file expected (its size or SHA-256 differs)")
            os.replace(part_path, os.path.join(folder, file_name))
        except BaseException:
            if os.path.exists(part_path):
                os.remove(part_path)
            raise
        bytes_of_the_files_before += size
        report_progress(bytes_of_the_files_before, bytes_to_download)


def build_kokoro_helper_command(voice_name, folder):
    """Returns the command of the helper process that speaks the lines of its stdin in a Kokoro
    voice (main): this Python running this file, which imports nothing of the app, so it runs
    wherever the app is installed, also in a pip user-site folder (which -I would leave out).
    -E leaves out PYTHONPATH, and the folder the script is in, not the current folder, comes first
    on its import path."""
    return [sys.executable, "-E", os.path.abspath(__file__),
            os.path.join(folder, KOKORO_MODEL_FILE_NAME), os.path.join(folder, KOKORO_VOICES_FILE_NAME), voice_name]


def write_wav_file(samples, sample_rate, wav_path):
    """Writes Kokoro's samples (floats from -1 to 1) as a 16-bit mono WAV file."""
    import numpy
    with wave.open(wav_path, "wb") as wav_file:
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)
        wav_file.setframerate(sample_rate)
        wav_file.writeframes((numpy.clip(samples, -1, 1) * 32767).astype(numpy.int16).tobytes())


def main():
    """The helper process: speaks each line of stdin, in turn, in the voice its arguments name.

    Arguments: the model file, the voices file, the voice's name.
    """
    from kokoro_onnx import Kokoro
    model_path, voices_path, voice_name = sys.argv[1:4]
    lines = [line.strip() for line in sys.stdin.read().splitlines() if line.strip()]
    kokoro = Kokoro(model_path, voices_path)
    with tempfile.TemporaryDirectory() as folder:
        for line_number, line in enumerate(lines):
            samples, sample_rate = kokoro.create(line, voice=voice_name, lang=KOKORO_LANGUAGES_BY_ACCENT_LETTER[voice_name[0]])
            wav_path = os.path.join(folder, f"{line_number}.wav")
            write_wav_file(samples, sample_rate, wav_path)
            subprocess.run([AFPLAY_PATH, wav_path], check=True)


if __name__ == "__main__":
    main()
