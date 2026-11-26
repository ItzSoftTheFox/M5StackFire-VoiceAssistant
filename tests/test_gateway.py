"""Offline gateway regressions; SDKs, RAG, serial hardware and TTS are replaced."""
import asyncio
import errno
import importlib.util
import io
import os
from pathlib import Path
import sys
import subprocess
import tempfile
import types
import unittest
from unittest.mock import AsyncMock, MagicMock, patch
import wave


ROOT = Path(__file__).resolve().parents[1]


class SerialError(OSError):
    pass


class SerialTimeout(SerialError):
    pass


def load_gateway():
    modules = {}
    for name in ('serial', 'edge_tts', 'groq', 'openai', 'ollama', 'dotenv',
                 'rich', 'rich.console', 'rich.panel', 'rich.live', 'rich.table', 'rich.text'):
        modules[name] = types.ModuleType(name)
    modules['serial'].SerialException = SerialError
    modules['serial'].SerialTimeoutException = SerialTimeout
    modules['serial'].Serial = MagicMock()
    modules['groq'].AsyncGroq = MagicMock()
    modules['openai'].AsyncOpenAI = MagicMock()
    modules['ollama'].AsyncClient = MagicMock()
    modules['dotenv'].load_dotenv = MagicMock()
    for module, symbol in [('rich.console', 'Console'), ('rich.panel', 'Panel'),
                           ('rich.live', 'Live'), ('rich.table', 'Table'), ('rich.text', 'Text')]:
        setattr(modules[module], symbol, MagicMock())
    spec = importlib.util.spec_from_file_location('gateway_under_test', ROOT / 'pc_gateway/main.py')
    gateway = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, modules):
        spec.loader.exec_module(gateway)
    return gateway


gateway = load_gateway()


class Ev3VoiceTests(unittest.IsolatedAsyncioTestCase):
    def test_recognizes_only_complete_commands(self):
        self.assertEqual(gateway.ev3_voice_command('Jeď dopředu!'), 'FORWARD')
        self.assertEqual(gateway.ev3_voice_command('Otoč se doleva.'), 'LEFT')
        self.assertEqual(gateway.ev3_voice_command('Zastav'), 'STOP')
        for text in ('nejezdi dopředu', 'nezastavuj', 'jeď dopředu a doprava', 'co je doprava'):
            self.assertIsNone(gateway.ev3_voice_command(text))

    async def test_robot_mode_does_not_call_assistant(self):
        ser = FakeSerial()
        with patch.object(gateway, 'read_audio', AsyncMock(return_value=b'xx')), \
             patch.object(gateway, 'process_audio_stt', AsyncMock(return_value='Jeď dopředu')), \
             patch.object(gateway, 'get_llm_responses') as assistant:
            await gateway.handle_audio(ser, 2, ev3_mode=True)
        self.assertEqual(ser.outgoing, b'CMD:EV3:FORWARD\nCMD:DONE\n')
        assistant.assert_not_called()

    async def test_unknown_robot_command_does_not_move(self):
        ser = FakeSerial()
        with patch.object(gateway, 'read_audio', AsyncMock(return_value=b'xx')), \
             patch.object(gateway, 'process_audio_stt', AsyncMock(return_value='nejezdi dopředu')):
            await gateway.handle_audio(ser, 2, ev3_mode=True)
        self.assertEqual(ser.outgoing, b'CMD:EV3_UNKNOWN\nCMD:DONE\n')


class FakeSerial:
    def __init__(self, incoming=b'', write_limit=None, ack_on_play=False, reply_on_play=b'ACK\n'):
        self.incoming = bytearray(incoming)
        self.outgoing = bytearray()
        self.write_limit = write_limit
        self.ack_on_play = ack_on_play
        self.reply_on_play = reply_on_play
        self.acked = False
        self.is_open = True
        self.closed = False

    @property
    def in_waiting(self):
        return len(self.incoming)

    def read(self, size):
        data = bytes(self.incoming[:size])
        del self.incoming[:size]
        return data

    def write(self, data):
        count = min(len(data), self.write_limit) if self.write_limit else len(data)
        self.outgoing.extend(data[:count])
        return count

    def flush(self):
        if self.ack_on_play and b'CMD:PLAY:' in self.outgoing and not self.acked:
            self.incoming.extend(self.reply_on_play)
            self.acked = True

    def reset_input_buffer(self):
        self.incoming.clear()

    def reset_output_buffer(self):
        pass

    def close(self):
        self.is_open = False
        self.closed = True


class ImportAndConfigTests(unittest.TestCase):
    def test_import_has_no_clients_rag_or_serial_initialization(self):
        module = load_gateway()
        self.assertIsNone(module.rag_retriever)
        self.assertIsNone(module.groq_client)
        module.AsyncGroq.assert_not_called()
        module.AsyncOpenAI.assert_not_called()
        module.OllamaClient.assert_not_called()
        module.serial.Serial.assert_not_called()
        module.load_dotenv.assert_not_called()

    def test_env_file_is_relative_to_gateway_not_cwd(self):
        env = {'GROQ_API_KEY': 'test', 'NVIDIA_API_KEY': 'test'}
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, env, clear=True):
            previous = Path.cwd()
            try:
                os.chdir(directory)
                with patch.object(gateway, 'load_dotenv') as load:
                    gateway.configure()
                load.assert_called_once_with(ROOT / 'pc_gateway/.env')
                self.assertFalse(gateway.USE_LOCAL_LLM)
            finally:
                os.chdir(previous)

    def test_invalid_or_missing_configuration_is_actionable(self):
        cases = [({}, 'GROQ_API_KEY'), ({'LLM_MODE': 'wrong'}, 'LLM_MODE'),
                 ({'GROQ_API_KEY': 'your_groq_key_here'}, 'GROQ_API_KEY'),
                 ({'GROQ_API_KEY': 'test'}, 'NVIDIA_API_KEY'),
                 ({'GROQ_API_KEY': 'test', 'LLM_MODE': 'cloud'}, 'NVIDIA_API_KEY')]
        for env, expected in cases:
            with self.subTest(expected=expected), patch.dict(os.environ, env, clear=True):
                with self.assertRaisesRegex(ValueError, expected):
                    gateway.configure()

    def test_cloud_mode_and_model_override(self):
        env = {'GROQ_API_KEY': 'test', 'NVIDIA_API_KEY': 'test', 'LLM_MODE': 'cloud',
               'LLM_CLOUD_MODEL': 'cloud-model', 'SERIAL_PORT': '/fake/serial'}
        with patch.dict(os.environ, env, clear=True):
            gateway.configure()
        self.assertFalse(gateway.USE_LOCAL_LLM)
        self.assertEqual(gateway.LLM_MODEL_REMOTE, 'cloud-model')

    def test_cloud_default_initializes_no_ollama(self):
        module = load_gateway()
        self.assertFalse(module.USE_LOCAL_LLM)
        self.assertEqual(module.LLM_MODEL_REMOTE, 'nvidia/nemotron-3.5-lightning-30b-a3b')
        rag = types.ModuleType('rag_engine')
        rag.initialize_rag = MagicMock(return_value=object())
        env = {'GROQ_API_KEY': 'test', 'NVIDIA_API_KEY': 'test'}
        with patch.dict(os.environ, env, clear=True), patch.dict(sys.modules, {'rag_engine': rag}):
            module.initialize_services()
        self.assertFalse(module.USE_LOCAL_LLM)
        module.AsyncGroq.assert_called_once()
        module.AsyncOpenAI.assert_called_once()
        module.OllamaClient.assert_not_called()
        self.assertIsNone(module.ollama_client)

    def test_local_mode_remains_optional_without_cloud_key(self):
        with patch.dict(os.environ, {'GROQ_API_KEY': 'test', 'LLM_MODE': 'local'}, clear=True):
            gateway.configure()
        self.assertTrue(gateway.USE_LOCAL_LLM)

    def test_serial_exclusive_option_is_posix_only(self):
        for platform in ('posix', 'nt'):
            with self.subTest(platform=platform), patch.object(gateway.os, 'name', platform), \
                    patch.object(gateway.serial, 'Serial') as serial_open:
                gateway.open_serial_port()
            options = serial_open.call_args.kwargs
            if platform == 'posix':
                self.assertIs(options['exclusive'], True)
            else:
                self.assertNotIn('exclusive', options)

    @unittest.skipUnless(os.name == 'posix', 'flock is POSIX-only')
    def test_two_process_lock_blocks_alias_before_services_and_releases(self):
        # The subprocess holds a real OS lock, but never opens a UART or API client.
        with tempfile.TemporaryDirectory() as directory:
            port = Path(directory) / 'device'
            port.touch()
            alias = Path(directory) / 'device-alias'
            alias.symlink_to(port)
            env = dict(os.environ, PYTHONPATH=str(ROOT / 'tests'), TMPDIR=directory)
            code = (
                'import sys; from test_gateway import gateway; '
                'ctx = gateway.serial_port_lock(sys.argv[1]); ctx.__enter__(); '
                'print("locked", flush=True); sys.stdin.readline(); ctx.__exit__(None, None, None)'
            )
            holder = subprocess.Popen([sys.executable, '-B', '-c', code, str(port)],
                                      stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                      stderr=subprocess.PIPE, text=True, env=env)
            try:
                import selectors
                with selectors.DefaultSelector() as selector:
                    selector.register(holder.stdout, selectors.EVENT_READ)
                    self.assertTrue(selector.select(timeout=5), 'lock holder did not start')
                self.assertEqual(holder.stdout.readline().strip(), 'locked')
                with patch.object(gateway.tempfile, 'gettempdir', return_value=directory):
                    with self.assertRaisesRegex(RuntimeError, 'already used by another gateway'):
                        with gateway.serial_port_lock(str(alias)):
                            self.fail('alias bypassed the held lock')
                    with gateway.serial_port_lock(str(Path(directory) / 'another-device')):
                        pass  # Different UARTs can have separate gateways.
                    with patch.object(gateway, 'SERIAL_PORT', str(alias)), \
                            patch.object(gateway, 'configure'), \
                            patch.object(gateway, 'initialize_services') as initialize, \
                            patch.object(gateway, 'main_loop', AsyncMock()) as loop:
                        self.assertEqual(gateway.main(), 1)
                    initialize.assert_not_called()
                    loop.assert_not_awaited()
                    _, stderr = holder.communicate(input='release\n', timeout=5)
                    self.assertEqual(holder.returncode, 0, stderr)
                    with gateway.serial_port_lock(str(alias)):
                        pass  # Process exit/release makes the same canonical port available.
            finally:
                if holder.poll() is None:
                    holder.kill()
                    holder.communicate(timeout=5)


class GatewayAsyncTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        gateway.serial_line_buffer.clear()
        gateway.ui_state = gateway.UIState()
        gateway.USE_LOCAL_LLM = True
        self.ui_patch = patch.object(gateway, 'update_ui')
        self.ui_patch.start()
        self.addCleanup(self.ui_patch.stop)

    async def test_fragmented_cancel_is_preserved_until_newline(self):
        ser = FakeSerial(b'CMD:CAN')
        self.assertFalse(gateway.is_cancelled(ser))
        ser.incoming.extend(b'CEL\n')
        self.assertTrue(gateway.is_cancelled(ser))
        self.assertEqual(gateway.ui_state.stt_text, 'CANCELLED')

    async def test_fragmented_device_error_preserves_user_text(self):
        ser = FakeSerial(b'CMD:ERROR:RX_IDLE_TIMEOUT received=12')
        gateway.ui_state.stt_text = 'Jak se máš?'
        self.assertFalse(gateway.is_cancelled(ser))
        ser.incoming.extend(b' expected=100\n')
        with self.assertRaisesRegex(gateway.DeviceError, 'RX_IDLE_TIMEOUT received=12 expected=100'):
            gateway.is_cancelled(ser)
        self.assertEqual(gateway.ui_state.stt_text, 'Jak se máš?')

    async def test_device_error_interrupts_pending_remote_operation(self):
        ser = FakeSerial(b'CMD:ERROR:SPEAKER_REJECTED\n')
        pending = AsyncMock(side_effect=asyncio.TimeoutError)
        with self.assertRaisesRegex(gateway.DeviceError, 'SPEAKER_REJECTED'):
            await gateway.cancellable(pending(), ser)
        self.assertNotEqual(gateway.ui_state.stt_text, 'CANCELLED')

    async def test_audio_read_consumes_exact_binary_frame(self):
        ser = FakeSerial(b'\x00\x01\x02\x03CMD:CANCEL\n')
        self.assertEqual(await gateway.read_audio(ser, 4), b'\x00\x01\x02\x03')
        self.assertTrue(gateway.is_cancelled(ser))

    async def test_invalid_audio_sizes_do_not_enter_stt(self):
        for size in (-1, 0, 3, gateway.MAX_AUDIO_BYTES + 2):
            with self.subTest(size=size), self.assertRaises(SerialError):
                await gateway.read_audio(FakeSerial(), size)

    async def test_partial_audio_timeout_requires_reconnect(self):
        ser = FakeSerial(b'\x01\x02')
        with patch.object(gateway, 'SERIAL_TIMEOUT', 0.005):
            with self.assertRaisesRegex(SerialTimeout, 'received 2/4 bytes'):
                await gateway.handle_audio(ser, 4)
        self.assertEqual(ser.outgoing, b'')
        self.assertEqual(gateway.ui_state.state, 'IDLE')

    async def test_stt_wav_has_expected_audio_contract(self):
        create = AsyncMock(return_value=types.SimpleNamespace(text='Ahoj'))
        client = types.SimpleNamespace(audio=types.SimpleNamespace(
            transcriptions=types.SimpleNamespace(create=create)))
        raw = b'\x00\x00\x01\x00'
        with patch.object(gateway, 'groq_client', client):
            self.assertEqual(await gateway.process_audio_stt(raw), 'Ahoj')
        with wave.open(io.BytesIO(create.call_args.kwargs['file'][1]), 'rb') as wav:
            self.assertEqual((wav.getnchannels(), wav.getsampwidth(), wav.getframerate()), (1, 2, 16000))
            self.assertEqual(wav.readframes(2), raw)

    async def test_timeout_cancels_remote_task(self):
        cleaned = asyncio.Event()
        async def hanging():
            try:
                await asyncio.Future()
            finally:
                cleaned.set()
        with self.assertRaises(asyncio.TimeoutError):
            await gateway.cancellable(hanging(), timeout=0.005)
        self.assertTrue(cleaned.is_set())

    async def test_user_cancel_cancels_remote_task_and_finishes_firmware(self):
        ser = FakeSerial(b'\x00\x00CMD:CANCEL\n')
        client = types.SimpleNamespace(audio=types.SimpleNamespace(
            transcriptions=types.SimpleNamespace(create=AsyncMock(side_effect=lambda **kw: None))))
        # Cancellation arrives while the transcription task is pending.
        async def hanging(**kwargs):
            await asyncio.Future()
        client.audio.transcriptions.create = hanging
        with patch.object(gateway, 'groq_client', client):
            await gateway.handle_audio(ser, 2)
        self.assertEqual(ser.outgoing, b'CMD:DONE\n')
        self.assertEqual(gateway.ui_state.state, 'IDLE')

    async def test_stt_rag_and_llm_failures_finish_firmware(self):
        for stage in ('stt', 'rag', 'llm'):
            ser = FakeSerial(b'\x00\x00')
            stt = AsyncMock(return_value=None if stage == 'stt' else 'Ahoj')
            retriever = types.SimpleNamespace(ainvoke=(
                AsyncMock(side_effect=RuntimeError('RAG unavailable')) if stage == 'rag'
                else AsyncMock(return_value=[])))
            local = types.SimpleNamespace(chat=AsyncMock(side_effect=RuntimeError('Ollama unavailable')))
            with self.subTest(stage=stage), patch.object(gateway, 'process_audio_stt', stt), \
                    patch.object(gateway, 'rag_retriever', retriever), \
                    patch.object(gateway, 'ollama_client', local), patch.object(gateway, 'nvidia_client', None):
                await gateway.handle_audio(ser, 2)
            # The device gets a reason code (on-screen notice) before DONE.
            notice = b'CMD:MSG:STT_FAILED\n' if stage == 'stt' else b'CMD:MSG:FAILED\n'
            self.assertEqual(ser.outgoing, notice + b'CMD:DONE\n')
            self.assertEqual(gateway.ui_state.state, 'IDLE')

    async def test_local_stream_stall_times_out_and_uses_cloud(self):
        async def stalled():
            await asyncio.Future()
            yield {}
        async def remote():
            yield types.SimpleNamespace(choices=[types.SimpleNamespace(
                delta=types.SimpleNamespace(content='Ahoj.'))])
        local = types.SimpleNamespace(chat=AsyncMock(return_value=stalled()))
        cloud = types.SimpleNamespace(chat=types.SimpleNamespace(completions=types.SimpleNamespace(
            create=AsyncMock(return_value=remote()))))
        retriever = types.SimpleNamespace(ainvoke=AsyncMock(return_value=[]))
        with patch.object(gateway, 'ollama_client', local), patch.object(gateway, 'nvidia_client', cloud), \
                patch.object(gateway, 'rag_retriever', retriever), patch.object(gateway, 'API_TIMEOUT', 0.005):
            result = [sentence async for sentence in gateway.get_llm_responses('test', FakeSerial())]
        self.assertEqual(result, ['Ahoj.'])
        cloud.chat.completions.create.assert_awaited_once()

    async def test_cloud_disables_thinking_only_for_verified_nemotron_model(self):
        default = 'nvidia/nemotron-3.5-lightning-30b-a3b'
        for model in (default, 'another-provider/model', default + '-variant'):
            async def remote():
                yield types.SimpleNamespace(choices=[types.SimpleNamespace(
                    delta=types.SimpleNamespace(content='Asistent je připraven.'))])
            create = AsyncMock(return_value=remote())
            cloud = types.SimpleNamespace(chat=types.SimpleNamespace(
                completions=types.SimpleNamespace(create=create)))
            retriever = types.SimpleNamespace(ainvoke=AsyncMock(return_value=[]))
            with self.subTest(model=model), patch.object(gateway, 'USE_LOCAL_LLM', False), \
                    patch.object(gateway, 'LLM_MODEL_REMOTE', model), \
                    patch.object(gateway, 'nvidia_client', cloud), \
                    patch.object(gateway, 'rag_retriever', retriever):
                sentences = [item async for item in gateway.get_llm_responses('test', FakeSerial())]
            self.assertEqual(sentences, ['Asistent je připraven.'])
            self.assertEqual(create.call_args.kwargs['model'], model)
            if model == default:
                self.assertEqual(create.call_args.kwargs['extra_body'],
                                 {'chat_template_kwargs': {'enable_thinking': False}})
            else:
                self.assertNotIn('extra_body', create.call_args.kwargs)

    async def test_no_cloud_restart_after_local_sentence_was_spoken(self):
        async def partial():
            yield {'message': {'content': 'První věta.'}}
            raise RuntimeError('stream lost')
        local = types.SimpleNamespace(chat=AsyncMock(return_value=partial()))
        cloud_create = AsyncMock()
        cloud = types.SimpleNamespace(chat=types.SimpleNamespace(completions=types.SimpleNamespace(create=cloud_create)))
        retriever = types.SimpleNamespace(ainvoke=AsyncMock(return_value=[]))
        with patch.object(gateway, 'ollama_client', local), patch.object(gateway, 'nvidia_client', cloud), \
                patch.object(gateway, 'rag_retriever', retriever):
            sentences = gateway.get_llm_responses('test', FakeSerial())
            self.assertEqual(await anext(sentences), 'První věta.')
            with self.assertRaisesRegex(RuntimeError, 'stream lost'):
                await anext(sentences)
        cloud_create.assert_not_awaited()

    async def test_tts_sends_exact_pcm_even_with_partial_writes(self):
        async def audio():
            yield {'type': 'audio', 'data': b'fake-mp3'}
        communicate = types.SimpleNamespace(stream=audio)
        process = types.SimpleNamespace(returncode=0,
            communicate=AsyncMock(return_value=(b'\x00\x01\x02\x03', b'')))
        ser = FakeSerial(write_limit=2, ack_on_play=True)
        gateway.ui_state.state = 'THINKING (LLM)'
        with patch.object(gateway.edge_tts, 'Communicate', return_value=communicate, create=True), \
                patch.object(gateway.asyncio, 'create_subprocess_exec', AsyncMock(return_value=process)):
            self.assertTrue(await gateway.stream_tts_to_m5(ser, 'Ahoj.'))
        self.assertEqual(ser.outgoing, b'CMD:PLAY:4\n\x00\x01\x02\x03')

    async def test_device_error_instead_of_ack_finishes_without_claiming_user_cancel(self):
        async def audio():
            yield {'type': 'audio', 'data': b'fake-mp3'}
        async def sentences(*args):
            yield 'Ahoj.'
        process = types.SimpleNamespace(returncode=0,
            communicate=AsyncMock(return_value=(b'\x00\x01', b'')))
        ser = FakeSerial(b'\x00\x00', ack_on_play=True,
                         reply_on_play=b'CMD:ERROR:RX_IDLE_TIMEOUT received=1 expected=2\n')
        gateway.ui_state.state = 'THINKING (LLM)'
        gateway.ui_state.stt_text = 'Ahoj'
        with patch.object(gateway, 'process_audio_stt', AsyncMock(return_value='Ahoj')), \
                patch.object(gateway, 'get_llm_responses', sentences), \
                patch.object(gateway.edge_tts, 'Communicate',
                             return_value=types.SimpleNamespace(stream=audio), create=True), \
                patch.object(gateway.asyncio, 'create_subprocess_exec', AsyncMock(return_value=process)), \
                patch.object(gateway, 'print_error') as error, \
                patch.object(gateway, 'print_message') as message:
            await gateway.handle_audio(ser, 2)
        error.assert_called_once()
        self.assertIn('RX_IDLE_TIMEOUT received=1 expected=2', error.call_args.args[0])
        message.assert_not_called()
        self.assertEqual(gateway.ui_state.stt_text, 'Ahoj')
        self.assertEqual(ser.outgoing, b'CMD:PLAY:2\n\x00\x01CMD:DONE\n')

    async def test_failed_tts_still_finishes_conversation(self):
        async def sentences(*args):
            yield 'Ahoj.'
        ser = FakeSerial(b'\x00\x00')
        with patch.object(gateway, 'process_audio_stt', AsyncMock(return_value='Ahoj')), \
                patch.object(gateway, 'get_llm_responses', sentences), \
                patch.object(gateway, 'stream_tts_to_m5', AsyncMock(return_value=False)):
            await gateway.handle_audio(ser, 2)
        self.assertEqual(ser.outgoing, b'CMD:DONE\n')

    async def test_cancel_during_conversion_kills_ffmpeg(self):
        async def audio():
            yield {'type': 'audio', 'data': b'fake-mp3'}
        ser = FakeSerial()
        process = types.SimpleNamespace(returncode=None, kill=MagicMock(), wait=AsyncMock())
        async def convert(**kwargs):
            ser.incoming.extend(b'CMD:CANCEL\n')
            await asyncio.Future()
        process.communicate = convert
        gateway.ui_state.state = 'THINKING (LLM)'
        with patch.object(gateway.edge_tts, 'Communicate',
                          return_value=types.SimpleNamespace(stream=audio), create=True), \
                patch.object(gateway.asyncio, 'create_subprocess_exec', AsyncMock(return_value=process)):
            with self.assertRaises(asyncio.CancelledError):
                await gateway.stream_tts_to_m5(ser, 'Ahoj.')
        process.kill.assert_called_once()
        process.wait.assert_awaited_once()
        self.assertEqual(ser.outgoing, b'')

    async def test_partial_play_write_error_does_not_append_control_into_pcm(self):
        ser = FakeSerial(b'\x00\x00')
        async def sentences(*args):
            yield 'Ahoj.'
        async def broken_play(*args):
            ser.outgoing.extend(b'CMD:PLAY:4\n\x00')
            raise SerialTimeout('write interrupted')
        with patch.object(gateway, 'process_audio_stt', AsyncMock(return_value='Ahoj')), \
                patch.object(gateway, 'get_llm_responses', sentences), \
                patch.object(gateway, 'stream_tts_to_m5', broken_play):
            with self.assertRaises(SerialTimeout):
                await gateway.handle_audio(ser, 2)
        self.assertEqual(ser.outgoing, b'CMD:PLAY:4\n\x00')
        self.assertEqual(gateway.ui_state.state, 'IDLE')

    async def test_main_loop_closes_serial_on_task_cancellation(self):
        ser = FakeSerial()
        # A real context manager substitutes Rich Live.
        from contextlib import nullcontext
        with patch.object(gateway.serial, 'Serial', return_value=ser), \
                patch.object(gateway, 'Live', return_value=nullcontext()), \
                patch.object(gateway, 'get_status_renderable', return_value=None):
            task = asyncio.create_task(gateway.main_loop())
            await asyncio.sleep(0.005)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertTrue(ser.closed)
        self.assertIsNone(gateway.live_ui)

    async def test_service_cleanup_uses_public_async_close(self):
        clients = [types.SimpleNamespace(close=AsyncMock()) for _ in range(3)]
        with patch.object(gateway, 'groq_client', clients[0]), \
                patch.object(gateway, 'nvidia_client', clients[1]), \
                patch.object(gateway, 'ollama_client', clients[2]):
            await gateway.close_services()
        for client in clients:
            client.close.assert_awaited_once()

    async def test_reconnect_stops_when_port_becomes_exclusively_owned(self):
        from contextlib import nullcontext
        ser = FakeSerial()
        ser.open = MagicMock(side_effect=SerialError(errno.EAGAIN, 'Could not exclusively lock port /fake'))
        conflict = SerialError('disconnected')
        with patch.object(gateway, 'open_serial_port', return_value=ser), \
                patch.object(gateway, 'Live', return_value=nullcontext()), \
                patch.object(gateway, 'get_status_renderable', return_value=None), \
                patch.object(gateway, 'read_protocol_line', side_effect=conflict), \
                patch.object(gateway.asyncio, 'sleep', AsyncMock()):
            with self.assertRaisesRegex(RuntimeError, 'automatic reconnect stopped'):
                await gateway.main_loop()
        ser.open.assert_called_once()
        self.assertTrue(ser.closed)


if __name__ == '__main__':
    unittest.main()
