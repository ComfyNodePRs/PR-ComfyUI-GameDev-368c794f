from .depth_to_layers import DepthToLayers
from .grid_slice import GridSlice

NODE_CLASS_MAPPINGS = {
    "depth to layers": DepthToLayers,
    "grid slice": GridSlice,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "depth to layers": "Depth to Layers",
    "grid slice": "Grid Slice",
}

WEB_DIRECTORY = "./js"
