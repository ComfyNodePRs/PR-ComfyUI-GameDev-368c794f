"""ComfyUI node backend for nearest-neighbor resize + dithering."""

import base64
from io import BytesIO

import numpy as np
import torch
from PIL import Image
from server import PromptServer  # type: ignore


class ResizeDither:
    """Resize image batches with nearest-neighbor and apply dithering."""

    BAYER_4X4 = torch.tensor(
        [
            [0, 8, 2, 10],
            [12, 4, 14, 6],
            [3, 11, 1, 9],
            [15, 7, 13, 5],
        ],
        dtype=torch.float32,
    )

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "images": ("IMAGE",),
                "width": ("INT", {"default": 256, "min": 1, "max": 8192}),
                "height": ("INT", {"default": 256, "min": 1, "max": 8192}),
                "dither_mode": (("positional", "floyd"), {"default": "positional"}),
            },
            "hidden": {
                "node_id": "UNIQUE_ID",
            },
        }

    RETURN_TYPES = ("IMAGE",)
    RETURN_NAMES = ("images",)
    FUNCTION = "transform"
    CATEGORY = "Game Development/Image Adjustments"
    DESCRIPTION = """
Resize each image in a batch using nearest-neighbor, then apply
binary dithering using either positional (ordered) Bayer dithering
or Floyd-Steinberg error diffusion.
"""

    @classmethod
    def _tensor_to_gray(cls, images):
        """Convert image batch tensor [B,H,W,C] to grayscale [B,H,W]."""
        if images.ndim != 4:
            raise ValueError(f"Unsupported image shape: {tuple(images.shape)}")

        if images.shape[-1] == 1:
            return (
                images[..., 0]
                .to(torch.float32)
                .mul(255.0)
                .round()
                .clamp(0.0, 255.0)
                .div(255.0)
            )

        if images.shape[-1] >= 3:
            rgb_u8 = (
                images[..., :3].to(torch.float32).mul(255.0).round().clamp(0.0, 255.0)
            )
            return rgb_u8.mean(dim=-1).div(255.0)

        raise ValueError(f"Unsupported channel count: {images.shape[-1]}")

    @classmethod
    def _resize_nearest(cls, gray_images, width, height):
        """Resize grayscale batch [B,H,W] to [B,height,width] with nearest-neighbor."""
        _, src_h, src_w = gray_images.shape
        y_idx = (
            torch.div(
                torch.arange(height, device=gray_images.device) * src_h,
                height,
                rounding_mode="floor",
            )
            .clamp(0, src_h - 1)
            .to(torch.int64)
        )
        x_idx = (
            torch.div(
                torch.arange(width, device=gray_images.device) * src_w,
                width,
                rounding_mode="floor",
            )
            .clamp(0, src_w - 1)
            .to(torch.int64)
        )
        return gray_images.index_select(1, y_idx).index_select(2, x_idx)

    @classmethod
    def _positional_dither(cls, gray_images):
        """Apply ordered Bayer dithering to grayscale batch [B,H,W]."""
        _, h, w = gray_images.shape
        bayer = cls.BAYER_4X4.to(device=gray_images.device)

        repeated = bayer.repeat((h + 3) // 4, (w + 3) // 4)[:h, :w]
        threshold_map = (repeated + 0.5) / 16.0
        threshold_map = threshold_map.clamp(0.0, 1.0).unsqueeze(0)

        return (gray_images >= threshold_map).to(torch.float32)

    @classmethod
    def _floyd_dither(cls, gray_images):
        """Apply Floyd-Steinberg dithering to grayscale batch [B,H,W]."""
        threshold = 0.5
        original_device = gray_images.device

        working = gray_images.detach().to("cpu", dtype=torch.float32).numpy()
        output = np.zeros_like(working, dtype=np.float32)

        for bi in range(working.shape[0]):
            img = working[bi].copy()
            out = output[bi]
            h, w = img.shape

            for y in range(h):
                for x in range(w):
                    old_pixel = img[y, x]
                    new_pixel = 1.0 if old_pixel >= threshold else 0.0
                    out[y, x] = new_pixel

                    error = old_pixel - new_pixel
                    if x + 1 < w:
                        img[y, x + 1] += error * (7.0 / 16.0)
                    if y + 1 < h:
                        if x > 0:
                            img[y + 1, x - 1] += error * (3.0 / 16.0)
                        img[y + 1, x] += error * (5.0 / 16.0)
                        if x + 1 < w:
                            img[y + 1, x + 1] += error * (1.0 / 16.0)

        return torch.from_numpy(output).to(device=original_device, dtype=torch.float32)

    @classmethod
    def _to_rgb_tensor(cls, mono_images):
        """Expand [B,H,W] monochrome batch to RGB [B,H,W,3]."""
        return mono_images.unsqueeze(-1).repeat(1, 1, 1, 3)

    @classmethod
    def _tensor_to_png_base64(cls, image_tensor):
        """Encode a single tensor image as PNG base64 for frontend previews."""
        img = image_tensor.detach().cpu().clamp(0.0, 1.0)

        if img.ndim == 2:
            arr = (img.numpy() * 255.0).round().astype(np.uint8)
            pil_img = Image.fromarray(arr, mode="L")
        elif img.ndim == 3 and img.shape[-1] == 1:
            arr = (img[..., 0].numpy() * 255.0).round().astype(np.uint8)
            pil_img = Image.fromarray(arr, mode="L")
        elif img.ndim == 3 and img.shape[-1] >= 3:
            arr = (img[..., :3].numpy() * 255.0).round().astype(np.uint8)
            pil_img = Image.fromarray(arr, mode="RGB")
        else:
            raise ValueError(f"Unsupported preview tensor shape: {tuple(img.shape)}")

        buffer = BytesIO()
        pil_img.save(buffer, format="PNG")
        return base64.b64encode(buffer.getvalue()).decode("utf-8")

    def _send_initial_data(
        self,
        node_id,
        before_image,
        after_image,
        width,
        height,
        dither_mode,
    ):
        """Send first-run preview payload to frontend."""
        PromptServer.instance.send_sync(
            "game_dev.resize_dither.initialise",
            {
                "node_id": node_id,
                "preview_before": self._tensor_to_png_base64(before_image),
                "preview_after": self._tensor_to_png_base64(after_image),
                "width": int(width),
                "height": int(height),
                "dither_mode": dither_mode,
            },
        )

    def transform(self, images, width, height, dither_mode, node_id=None):
        """ComfyUI entry point for batch resize + dithering."""
        width = int(width)
        height = int(height)

        gray = self._tensor_to_gray(images)
        resized = self._resize_nearest(gray, width, height)

        if dither_mode == "floyd":
            dithered = self._floyd_dither(resized)
        else:
            dithered = self._positional_dither(resized)

        output = self._to_rgb_tensor(dithered)

        if node_id:
            self._send_initial_data(
                node_id=node_id,
                before_image=images[0],
                after_image=output[0],
                width=width,
                height=height,
                dither_mode=dither_mode,
            )

        return (output,)
