# Third-party notices

The ReelSubs AppImage includes these separately licensed components:

- FFmpeg `n8.1.4-45-gf8dfad3613`, built and distributed by
  [BtbN/FFmpeg-Builds](https://github.com/BtbN/FFmpeg-Builds) under the GNU
  Lesser General Public License, version 2.1 or later. The exact upstream
  archive and SHA-256 are pinned in `packaging/pre_package.sh`; its license
  files are included under `usr/share/licenses/ReelSubs/ffmpeg/`. The matching
  source revision is available at
  <https://github.com/FFmpeg/FFmpeg/commit/f8dfad3613>.
- Windows and macOS ZIP builds include the FFmpeg executable distributed by
  the `imageio-ffmpeg` project. Its release package metadata and license are
  available from <https://github.com/imageio/imageio-ffmpeg>.
- Python packages and downloaded models retain their respective upstream
  licenses, terms, and access restrictions. See each project and model card
  before redistribution.
- The setup wizard downloads Ollama `v0.40.26` from its official GitHub
  release and verifies the pinned architecture-specific SHA-256 before
  extraction. Ollama is not embedded in the AppImage. Its source and license
  are available from <https://github.com/ollama/ollama>.
- The AppImage runtime is distributed under Apache-2.0. Its license and source
  are available from <https://github.com/ssh-mitm/appimage>.
