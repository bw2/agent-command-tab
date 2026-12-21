import hashlib
import os
import pathlib
import tempfile
import unittest

from agent_command_tab.kokoro_speech import (KOKORO_ENGLISH_VOICE_NAMES, describe_kokoro_voice, download_kokoro_files,
                                             explain_why_kokoro_isnt_installed, kokoro_files_are_downloaded)


def make_release_folder(folder, contents_by_file_name):
    """Writes the files of a stand-in release and returns (its file:// URL, (file name, size, SHA-256) of each)."""
    os.makedirs(folder)
    for file_name, contents in contents_by_file_name.items():
        with open(os.path.join(folder, file_name), "wb") as release_file:
            release_file.write(contents)
    return (pathlib.Path(folder).as_uri(),
            [(file_name, len(contents), hashlib.sha256(contents).hexdigest()) for file_name, contents in contents_by_file_name.items()])


class WhyKokoroIsntInstalledTests(unittest.TestCase):
    def test_the_note_names_what_kept_kokoro_out(self):
        self.assertIn("need Python 3.13 or earlier, and this copy of the app runs on Python 3.14",
                      explain_why_kokoro_isnt_installed((3, 14), "26.1"))
        self.assertIn("need macOS 13 or later, and this Mac runs macOS 12.7.4", explain_why_kokoro_isnt_installed((3, 13), "12.7.4"))
        # macOS 13 or later now, with a Python Kokoro installs on: the app was installed before an upgrade.
        self.assertIn("Reinstalling the app installs it", explain_why_kokoro_isnt_installed((3, 12), "13.0"))


class KokoroVoiceTitlesTests(unittest.TestCase):
    def test_titles_say_the_accent_and_gender(self):
        self.assertEqual(describe_kokoro_voice("af_heart"), "Heart (American, female)")
        self.assertEqual(describe_kokoro_voice("bm_george"), "George (British, male)")
        self.assertEqual(KOKORO_ENGLISH_VOICE_NAMES[0], "af_heart")  # the default, first in the settings
        self.assertEqual(len(set(map(describe_kokoro_voice, KOKORO_ENGLISH_VOICE_NAMES))), len(KOKORO_ENGLISH_VOICE_NAMES))


class DownloadKokoroFilesTests(unittest.TestCase):
    def test_the_files_are_downloaded_once_and_checked(self):
        with tempfile.TemporaryDirectory() as folder:
            release_url, kokoro_files = make_release_folder(os.path.join(folder, "release"),
                                                            {"model.onnx": b"model " * 1000, "voices.bin": b"voices"})
            kokoro_folder = os.path.join(folder, "kokoro")
            self.assertFalse(kokoro_files_are_downloaded(kokoro_folder, kokoro_files))
            progress = []
            download_kokoro_files(kokoro_folder, lambda *bytes_done_and_to_do: progress.append(bytes_done_and_to_do),
                                  release_url, kokoro_files)
            self.assertTrue(kokoro_files_are_downloaded(kokoro_folder, kokoro_files))
            self.assertEqual(progress[-1], (6006, 6006))
            self.assertEqual(sorted(os.listdir(kokoro_folder)), ["model.onnx", "voices.bin"])  # no .part file left
            # A file already there isn't downloaded again.
            os.remove(os.path.join(kokoro_folder, "voices.bin"))
            progress.clear()
            download_kokoro_files(kokoro_folder, lambda *bytes_done_and_to_do: progress.append(bytes_done_and_to_do),
                                  release_url, kokoro_files)
            self.assertEqual((progress[-1], {bytes_to_do for _, bytes_to_do in progress}), ((6, 6), {6}))

    def test_a_file_that_isnt_the_one_expected_is_refused_and_deleted(self):
        with tempfile.TemporaryDirectory() as folder:
            release_url, kokoro_files = make_release_folder(os.path.join(folder, "release"), {"model.onnx": b"model"})
            kokoro_files = [(file_name, size, "0" * 64) for file_name, size, _ in kokoro_files]  # another fingerprint
            kokoro_folder = os.path.join(folder, "kokoro")
            with self.assertRaisesRegex(OSError, "isn't the file expected"):
                download_kokoro_files(kokoro_folder, lambda *_: None, release_url, kokoro_files)
            self.assertEqual(os.listdir(kokoro_folder), [])

    def test_a_missing_file_raises_an_os_error(self):
        with tempfile.TemporaryDirectory() as folder:
            release_url, _ = make_release_folder(os.path.join(folder, "release"), {})
            with self.assertRaises(OSError):
                download_kokoro_files(os.path.join(folder, "kokoro"), lambda *_: None, release_url, [("model.onnx", 5, "0" * 64)])


if __name__ == "__main__":
    unittest.main()
