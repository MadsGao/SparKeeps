"""Keep MLX word alignment on the desktop's NumPy-only ASR runtime."""


def prepare_timing(module):
    source = module.read_text()
    # The pinned Whisper code already reflect-pads the time axis. Take
    # medians over just the valid windows instead of padding and trimming.
    start = source.index("    result = signal.medfilt(")
    end = source.index("    if ndim <= 2:", start)
    source = source[:start] + """    windows = np.lib.stride_tricks.sliding_window_view(x.astype(np.float32), filter_width, axis=-1)
    result = np.median(windows, axis=-1)

""" + source[end:]
    for line in ("import numba", "from scipy import signal", "@numba.jit(nopython=True)",
                 "@numba.jit(nopython=True, parallel=True)"):
        if source.count(line + "\n") != 1:
            raise RuntimeError("Unexpected MLX Whisper timing module")
        source = source.replace(line + "\n", "")
    module.write_text(source)
