package main

import (
	"bytes"
	"encoding/binary"
	"fmt"
	"math"
	"os"
	"os/exec"
	"testing"
)

func testToneWAV(t *testing.T) []byte {
	t.Helper()
	const rate = 8000
	const samples = rate / 2
	var out bytes.Buffer
	out.WriteString("RIFF")
	binary.Write(&out, binary.LittleEndian, uint32(36+samples*2))
	out.WriteString("WAVEfmt ")
	for _, value := range []any{uint32(16), uint16(1), uint16(1), uint32(rate), uint32(rate * 2), uint16(2), uint16(16)} {
		if err := binary.Write(&out, binary.LittleEndian, value); err != nil {
			t.Fatal(err)
		}
	}
	out.WriteString("data")
	binary.Write(&out, binary.LittleEndian, uint32(samples*2))
	for i := 0; i < samples; i++ {
		binary.Write(&out, binary.LittleEndian, int16(8000*math.Sin(2*math.Pi*440*float64(i)/rate)))
	}
	return out.Bytes()
}

func TestFFMpegConversionModes(t *testing.T) {
	ffmpeg := NewFFMpeg()
	if !ffmpeg.available {
		if os.Getenv("RDIO_REQUIRE_FFMPEG") == "1" {
			t.Fatal("ffmpeg is required for release validation")
		}
		t.Skip("ffmpeg is unavailable; release image requires it")
	}
	for _, mode := range []uint{AUDIO_CONVERSION_DISABLED, AUDIO_CONVERSION_ENABLED, AUDIO_CONVERSION_ENABLED_NORM, AUDIO_CONVERSION_ENABLED_LOUD_NORM} {
		t.Run(fmt.Sprint(mode), func(t *testing.T) {
			call := NewCall()
			call.Audio, call.AudioFilename, call.AudioMime = testToneWAV(t), "tone.wav", "audio/wav"
			call.System, call.Talkgroup = NewSystem(), NewTalkgroup()
			before := append([]byte(nil), call.Audio...)
			if err := ffmpeg.Convert(call, NewSystems(), NewTags(), mode); err != nil {
				t.Fatal(err)
			}
			if mode == AUDIO_CONVERSION_DISABLED {
				if !bytes.Equal(before, call.Audio) || call.AudioFilename != "tone.wav" || call.AudioMime != "audio/wav" {
					t.Fatal("disabled conversion changed recording")
				}
				return
			}
			if call.AudioFilename != "tone.m4a" || call.AudioMime != "audio/mp4" || bytes.Equal(before, call.Audio) {
				t.Fatal("conversion did not produce M4A")
			}
			command := exec.Command("ffmpeg", "-v", "error", "-i", "pipe:0", "-f", "s16le", "-acodec", "pcm_s16le", "pipe:1")
			command.Stdin = bytes.NewReader(call.Audio)
			decoded, err := command.Output()
			if err != nil || len(decoded) == 0 {
				t.Fatalf("converted audio cannot be decoded: %v", err)
			}
			if bytes.Equal(decoded, make([]byte, len(decoded))) {
				t.Fatal("converted tone became silent")
			}
		})
	}
}
