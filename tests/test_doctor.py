"""Check configuration diagnostics without installed AI libraries or hardware."""

from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from pc_gateway import doctor


class DoctorTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.base = Path(self.directory.name)
        documents = self.base / 'documents' / 'Educanet'
        documents.mkdir(parents=True)
        (documents / 'school.md').write_text('Škola', encoding='utf-8')
        for mock in (
            patch.object(doctor, 'BASE_PATH', self.base),
            patch.object(doctor.metadata, 'version', return_value='installed'),
            patch.object(doctor.shutil, 'which', return_value='/usr/bin/ffmpeg'),
        ):
            mock.start()
            self.addCleanup(mock.stop)

    def test_missing_device_and_credentials_are_reported_together(self):
        errors, _ = doctor.local_checks({'SERIAL_PORT': str(self.base / 'absent-device')})
        self.assertTrue(any('GROQ_API_KEY' in message for message in errors))
        self.assertTrue(any('neexistuje' in message for message in errors))

    def test_cloud_mode_requires_cloud_credentials(self):
        errors, _ = doctor.local_checks({'GROQ_API_KEY': 'secret', 'LLM_MODE': 'cloud'})
        self.assertTrue(any('NVIDIA_API_KEY' in message for message in errors))
        self.assertFalse(any('secret' in message for message in errors))

    def test_template_keys_are_rejected(self):
        for value in ('', 'your_groq_api_key_here', 'vas_klic', '<key>'):
            self.assertFalse(doctor.check_key({'GROQ_API_KEY': value}, 'GROQ_API_KEY'))

    def test_ollama_check_reads_model_list_without_credentials(self):
        response = io.BytesIO(json.dumps({'models': [{'name': 'qwen3:8b'}]}).encode())
        with patch.object(doctor.urllib.request, 'urlopen', return_value=response) as request:
            self.assertEqual(doctor.check_ollama({'GROQ_API_KEY': 'private'}), [])
        request.assert_called_once_with('http://localhost:11434/api/tags', timeout=3)

    def test_local_failure_can_use_configured_cloud_fallback(self):
        settings = {'LLM_MODE': 'local', 'NVIDIA_API_KEY': 'private'}
        with patch.object(doctor, 'load_settings', return_value=settings), \
             patch.object(doctor, 'local_checks', return_value=([], [])), \
             patch.object(doctor, 'check_ollama', return_value=['Ollama unavailable']), \
             redirect_stdout(io.StringIO()) as output:
            self.assertEqual(doctor.main(['--check-ollama']), 0)
        self.assertNotIn('private', output.getvalue())

    def test_env_resolution_is_gateway_relative_with_shell_precedence(self):
        (self.base / '.env').write_text('LLM_MODE=cloud\n', encoding='utf-8')
        # Use the real dotenv parser when available; this test never initializes AI.
        try:
            import dotenv
        except ImportError:
            self.skipTest('python-dotenv not installed in this interpreter')
        with patch.dict(doctor.os.environ, {'LLM_MODE': 'local'}, clear=True):
            self.assertEqual(doctor.load_settings()['LLM_MODE'], 'local')
        with patch.dict(doctor.os.environ, {}, clear=True):
            self.assertEqual(doctor.load_settings()['LLM_MODE'], 'cloud')


if __name__ == '__main__':
    unittest.main()
