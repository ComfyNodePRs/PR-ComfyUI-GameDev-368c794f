from .depth_to_layers import DepthToLayers
from .grid_slice import GridSlice
from .resize_dither import ResizeDither

NODE_CLASS_MAPPINGS = {
    "depth to layers": DepthToLayers,
    "grid slice": GridSlice,
    "resize and dither": ResizeDither,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "depth to layers": "Depth to Layers",
    "grid slice": "Grid Slice",
    "resize and dither": "Resize + Dither",
}

WEB_DIRECTORY = "./js"
