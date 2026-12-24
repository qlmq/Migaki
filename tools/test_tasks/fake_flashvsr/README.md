A stand-in for the FlashVSR+ folder, for tools/check_flashvsr.py: `inference/run_stream.py`
speaks run_stream's protocol (`--progress-json` lines, `cancel` on stdin, a temporary file
announced with the `temporary` event) without a model or a GPU.
