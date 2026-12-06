Pokémon Upscaler (for Rip Station)
===================================

What it does
  Rip Station on the NAS puts every Pokémon DVD episode it files in its Upscaler queue. This program asks
  Rip Station for the next one, copies it from TV Shows (Z:), upscales it to 1080p on the RTX 5080 and sends it
  back. Rip Station files it next to the DVD episode as "... - 1080p Upscale.mkv" and Jellyfin plays it by
  default. The DVD episode ("... - 480p DVD.mkv") is never changed.

  Steps for each episode: undo the DVD's 3:2 pulldown (back to the original 23.976 fps), deinterlace and square
  the pixels (ffmpeg), Real-ESRGAN on the graphics card (TensorRT, or Video2X), then the DVD's sound, subtitles and chapters
  are copied back in as they are. It works on two episodes at the same time (see atOnce below).

Files
  Install.cmd          Starts it now and every time you sign in (a shortcut in your Startup folder).
                       It runs in the background with no window, so there is nothing to close by accident.
  Uninstall.cmd        Stops it and removes that shortcut.
  Self test.cmd        Runs a made-up 30-second DVD clip through the same steps. Nothing is sent to the NAS.
  config.json          Settings: Rip Station's address, the TV Shows drive, the model, the encoder and quality.
  key.txt              Rip Station's permission for this PC (made when you press "Let it in").
  logs\               One log file per month.
  tools\              Video2X 6.4.0 and FFmpeg 9.1, and tools\vs: portable VapourSynth R79 with vs-mlrt
                       v15.16 (TensorRT 10.16, the realesr-animevideov3 model, FFMS2 5.0). Python for it is
                       downloaded from python.org the first time.
  work\               Temporary files while an episode is being upscaled. Cleared after each one.

Pause / resume
  In Rip Station, press Upscaler, then Pause. The PC stops right away and that episode starts over later.
  Is it running? The Upscaler page in Rip Station says "connected" when the PC checked in within 2 minutes.
  What is it doing? See the newest file in logs\.

Settings in config.json
  model        realesr-animevideov3 (default), realesrgan-plus-anime or realesrgan-plus
  deinterlace  the ffmpeg filter used before upscaling (empty = none)
  encoder      hevc_nvenc (graphics card, default) or libx265 (processor, slower)
  quality      18 = very high (lower = bigger files)
  atOnce       episodes upscaled at the same time, 1 to 4 (default 2), until Rip Station says otherwise:
               "Episodes at once" on its Upscaler page wins (pick 1 while you play games). The graphics card isn't fully busy with
               one, so two get through the queue about 1.5 times as fast. More than 2 rarely helps.
  engine       tensorrt (default): the realesr-animevideov3 model compiled for the graphics card with TensorRT
               (several times faster than Video2X; the first episode spends a few minutes preparing it).
               If TensorRT fails, that episode is done with Video2X instead. video2x = always Video2X.
  ivtc         true (default): turn the DVD's 30 fps TV video back into the 24 fps animation it was made from.
               Camera pans play smoothly and there are 20% fewer frames to upscale. false keeps 29.97 fps.

Maintained in the Rip Station repo (Gitriks-Dev/rip-station, folder pc-upscaler).
