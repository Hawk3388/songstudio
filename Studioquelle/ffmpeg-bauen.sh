#!/bin/bash
# Baut das kleine FFmpeg für Songstudio: nur Ton, nur die Filter und Formate aus profi_mix.py.
# Aufruf in Git Bash: bash Studioquelle/ffmpeg-bauen.sh ARBEITSORDNER
# gcc, make und nasm müssen im PATH liegen, zum Beispiel aus https://github.com/skeeto/w64devkit
# und https://www.nasm.us. Das Ergebnis liegt in StudioLaufzeit/ffmpeg, dort sucht es Bauen.ps1.
set -euo pipefail
ziel="$(cd "$(dirname "$0")/.." && pwd)/StudioLaufzeit/ffmpeg"
mkdir -p "$1"; cd "$1"; ordner="$(pwd)"
export TMPDIR="$ordner/tmp"; mkdir -p "$TMPDIR"  # configure verträgt keine Backslashes

holen() {  # Adresse, Datei, SHA-256
  [ -f "$2" ] || curl -fL --retry 3 -o "$2" "$1"
  echo "$3 *$2" | sha256sum -c -
}
holen https://ffmpeg.org/releases/ffmpeg-7.1.tar.xz ffmpeg-7.1.tar.xz 40973d44970dbc83ef302b0609f2e74982be2d85916dd2ee7472d30678a7abe6
holen https://downloads.sourceforge.net/project/lame/lame/3.100/lame-3.100.tar.gz lame-3.100.tar.gz ddfe36cab873794038ae2c1210557ad34857a4b6bdc515785d1da9e175b1da1e
rm -rf ffmpeg-7.1 lame-3.100 lame
tar xf ffmpeg-7.1.tar.xz; tar xf lame-3.100.tar.gz

cd lame-3.100
./configure --host=x86_64-w64-mingw32 --build=x86_64-w64-mingw32 --disable-frontend --disable-decoder
# Ohne libtool und make: Beide stolpern über das Leerzeichen in C:/Program Files/Git.
gcc -O2 -std=gnu11 -w -DHAVE_CONFIG_H -I. -Iinclude -Ilibmp3lame -Impglib -c libmp3lame/*.c libmp3lame/vector/xmm_quantize_sub.c
mkdir -p "$ordner/lame/include/lame" "$ordner/lame/lib"
cp include/lame.h "$ordner/lame/include/lame/"
ar rcs "$ordner/lame/lib/libmp3lame.a" ./*.o

cd ../ffmpeg-7.1
./configure --arch=x86_64 --target-os=mingw32 --cc=gcc --disable-everything --disable-autodetect --disable-doc --disable-debug \
  --disable-network --disable-avdevice --disable-swscale --disable-ffplay --disable-ffprobe --enable-libmp3lame \
  --extra-cflags="-I../lame/include" --extra-ldflags="-L../lame/lib -static" \
  --enable-protocol=file,pipe \
  --enable-demuxer=wav,w64,aiff,mp3,flac,ogg,mov,aac,matroska \
  --enable-parser=mpegaudio,flac,vorbis,opus,aac \
  --enable-decoder=pcm_u8,pcm_s16le,pcm_s16be,pcm_s24le,pcm_s24be,pcm_s32le,pcm_f32le,pcm_f64le,mp3float,flac,vorbis,opus,aac,alac \
  --enable-encoder=pcm_s16le,pcm_s24le,pcm_f32le,libmp3lame,aac \
  --enable-muxer=wav,mp3,mp4,null,pcm_f32le \
  --enable-filter=aformat,anull,aresample,atrim,volume,highpass,equalizer,deesser,acompressor,asoftclip,alimiter,loudnorm
make SHELL=sh -j4 ffmpeg.exe
strip ffmpeg.exe

mkdir -p "$ziel"
cp ffmpeg.exe "$ziel/ffmpeg.exe"
{ echo "FFmpeg 7.1 (https://ffmpeg.org/releases/ffmpeg-7.1.tar.xz), LGPL 2.1 oder neuer"
  echo "mit LAME 3.100 (https://lame.sourceforge.io), LGPL 2 oder neuer."
  echo "Unverändert gebaut mit Studioquelle/ffmpeg-bauen.sh aus https://github.com/Hawk3388/songstudio"
  echo; cat COPYING.LGPLv2.1; } > "$ziel/LICENSE"
ls -l "$ziel"
