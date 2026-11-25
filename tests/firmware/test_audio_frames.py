"""Compile the firmware's actual frame helpers against a simulated UART.

Run with: python3 -B tests/firmware/test_audio_frames.py
This does not open a serial port or build/upload ESP32 firmware.
"""

from pathlib import Path
import subprocess
import tempfile
import unittest


SOURCE = Path(__file__).resolve().parents[2] / "src" / "main.cpp"


def function_source(source, signature):
    start = source.index(signature)
    opening = source.index("{", start)
    depth = 1
    end = opening + 1
    while depth:
        depth += (source[end] == "{") - (source[end] == "}")
        end += 1
    return source[start:end]


HARNESS = r'''
#include <cassert>
#include <cstdint>
#include <cstring>
#include <string>
#include <vector>
#include <utility>
#include <algorithm>
#include <cstdarg>
#include <cstdio>
using String = std::string;
uint32_t receive_count = 0;
uint32_t receive_expected = 0;
const char* receive_error = nullptr;
bool finished = false;
void finishConversation() { finished = true; }
uint32_t clock_ms = 0;
uint32_t cancel_at = UINT32_MAX;
uint32_t millis() { return clock_ms; }
void delay(uint32_t duration) { clock_ms += duration; }
void updateLEDs() {}
void updateDynamicUI() {}
struct {
    void update() {}
    struct {
        bool wasPressed() {
            if (clock_ms >= cancel_at) { cancel_at = UINT32_MAX; return true; }
            return false;
        }
    } BtnC;
} M5;
struct {
    std::vector<std::pair<uint32_t, uint8_t>> bytes;
    size_t offset = 0;
    std::string output;
    int available() {
        size_t count = 0;
        while (offset + count < bytes.size() && bytes[offset + count].first <= clock_ms) ++count;
        return count;
    }
    int read() { return available() ? bytes[offset++].second : -1; }
    size_t read(uint8_t* buffer, size_t count) {
        size_t copied = 0;
        while (copied < count && available()) buffer[copied++] = read();
        return copied;
    }
    void printf(const char* format, ...) {
        char buffer[128];
        va_list arguments;
        va_start(arguments, format);
        std::vsnprintf(buffer, sizeof(buffer), format, arguments);
        va_end(arguments);
        output += buffer;
    }
} Serial;
// Firmware transport shims (USB serial path; WiFi uses the same Stream API).
auto& link() { return Serial; }
size_t linkReadBulk(uint8_t* buffer, size_t count) { return Serial.read(buffer, count); }
void reset() {
    clock_ms = 0;
    cancel_at = UINT32_MAX;
    Serial.bytes.clear();
    Serial.output.clear();
    Serial.offset = 0;
    finished = false;
}
'''

CASES = r'''
int main(int argc, char** argv) {
    assert(argc == 2);
    std::string test = argv[1];
    uint32_t size = 0;
    bool cancelled = false;
    uint8_t guarded[6] = {99, 0, 0, 0, 0, 88};
    reset();
    if (test == "sizes") {
        assert(parseAudioSize("0", size) && size == 0);
        assert(parseAudioSize("2", size) && size == 2);
        assert(parseAudioSize("960000", size) && size == BUFFER_SIZE);
        for (const auto& invalid : {"", "-2", "+2", "2garbage", " 2", "1", "960002", "4294967296", "99999999999999999999"}) {
            assert(!parseAudioSize(invalid, size));
        }
    } else if (test == "fragmented") {
        Serial.bytes = {{0, 10}, {500, 11}, {1200, 12}, {1800, 13}};
        assert(receiveAudio(guarded + 1, 4, cancelled));
        assert(!cancelled && clock_ms > 1000);
        assert(guarded[0] == 99 && guarded[5] == 88);
        assert(guarded[1] == 10 && guarded[4] == 13);
    } else if (test == "partial_timeout") {
        Serial.bytes = {{0, 10}, {500, 11}};
        assert(!receiveAudio(guarded + 1, 4, cancelled));
        assert(clock_ms == 1500 && Serial.offset == 2);
        assert(guarded[0] == 99 && guarded[5] == 88);
        handleReceiveError();
        assert(finished && Serial.output == "CMD:ERROR:RX_IDLE_TIMEOUT received=2 expected=4\n");
    } else if (test == "cancel_drain") {
        Serial.bytes = {{0, 10}, {500, 11}, {600, 12}, {700, 13}, {800, 42}};
        cancel_at = 550;
        assert(receiveAudio(guarded + 1, 4, cancelled));
        assert(cancelled && Serial.offset == 4);
        assert(guarded[1] == 10 && guarded[2] == 11 && guarded[3] == 0 && guarded[4] == 0);
        assert(guarded[0] == 99 && guarded[5] == 88);
    } else if (test == "discard") {
        Serial.bytes = {{0, 10}, {0, 11}, {0, 12}, {0, 13}, {0, 42}};
        assert(receiveAudio(nullptr, 4, cancelled));
        assert(Serial.offset == 4 && Serial.read() == 42);
    } else if (test == "binary") {
        const std::string bytes = "CMD:DONE\n";
        uint8_t buffer[32] = {};
        for (uint8_t value : bytes) Serial.bytes.push_back({0, value});
        assert(receiveAudio(buffer, bytes.size(), cancelled));
        assert(std::memcmp(buffer, bytes.data(), bytes.size()) == 0);
    } else if (test == "max_frame") {
        std::vector<uint8_t> buffer(BUFFER_SIZE + 2, 77);
        for (uint32_t i = 0; i < BUFFER_SIZE; ++i) Serial.bytes.push_back({i / 100, uint8_t(i)});
        assert(receiveAudio(buffer.data() + 1, BUFFER_SIZE, cancelled));
        assert(buffer.front() == 77 && buffer.back() == 77);
        assert(buffer[1] == 0 && buffer[BUFFER_SIZE] == uint8_t(BUFFER_SIZE - 1));
    } else if (test == "total_timeout") {
        for (uint32_t i = 0; i < 40; ++i) Serial.bytes.push_back({i * 900, uint8_t(i)});
        uint8_t buffer[40] = {};
        assert(!receiveAudio(buffer, sizeof(buffer), cancelled));
        assert(clock_ms == 16000 && !cancelled);
        handleReceiveError();
        assert(finished && Serial.output == "CMD:ERROR:RX_FRAME_TIMEOUT received=18 expected=40\n");
    } else if (test == "device_error") {
        handleProtocolError("SPEAKER_REJECTED");
        assert(finished && Serial.output == "CMD:ERROR:SPEAKER_REJECTED\n");
        assert(Serial.output.find("CMD:CANCEL") == std::string::npos);
    } else {
        assert(false);
    }
}
'''


class AudioFrameTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory(prefix="m5-firmware-tests-")
        cls.addClassCleanup(cls.directory.cleanup)
        source = SOURCE.read_text()
        constants_start = source.index("const uint32_t SAMPLE_RATE")
        constants_end = source.index("int16_t* audio_buffer")
        helpers = "\n".join(
            function_source(source, signature)
            for signature in ("bool parseAudioSize(", "bool receiveAudio(", "void handleProtocolError(", "void handleReceiveError(")
        )
        path = Path(cls.directory.name)
        cpp = path / "audio_frames.cpp"
        cpp.write_text(HARNESS + source[constants_start:constants_end] + helpers + CASES)
        cls.binary = path / "audio_frames"
        subprocess.run(
            ["g++", "-std=c++17", "-Wall", "-Wextra", "-Werror", str(cpp), "-o", str(cls.binary)],
            check=True,
        )

    def test_audio_frames(self):
        for case in ("sizes", "fragmented", "partial_timeout", "cancel_drain", "discard", "binary", "max_frame", "total_timeout", "device_error"):
            with self.subTest(case=case):
                subprocess.run([str(self.binary), case], check=True)


if __name__ == "__main__":
    unittest.main()
