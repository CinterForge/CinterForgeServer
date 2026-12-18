#pip install openai
# --- Standard library ---
import os
import sys
import json
from sys import platform


import time
import shutil
import subprocess
from datetime import datetime
from urllib.parse import urljoin
from urllib.request import pathname2url
from typing import Callable, NoReturn

# --- Third-party libs ---
os.environ["PYTORCH_ENABLE_MPS_FALLBACK"] = "1"

os.environ.pop("METAL_DEVICE_WRAPPER_TYPE", None)
os.environ.pop("MTL_DEBUG_LAYER", None)
os.environ.pop("METAL_ERROR_MODE", None)


import torch
import requests
import numpy as np
from PIL import Image, ImageOps
from tqdm.auto import tqdm

import discord
import re
from typing import List, Tuple, Dict, Optional
import os
import re
from typing import List, Tuple, Dict

# --- Hugging Face / Transformers ---
import transformers
from transformers import AutoModelForCausalLM, AutoTokenizer
from diffusers import StableDiffusionXLPipeline, StableDiffusionPipeline, AutoPipelineForImage2Image

from cf.io.CinterLog import print_log
from cf.io.CinterFileIO import resource_path, cinterforgeScansPath, cinterforgeControlCardsPath, cinterforgeCardsPath, cinterforgeDLCInstallPath, cinterforgeDLCAssetPath, cinterforgeProgressImagesPath, cinterforgeCardStoragePathForUCI, has_nvidia_gpu
from cf.ai.CinterAIRuntime import CinterImageRequest, CinterAIRuntime
from cf.ai.CinterWorkflowCoordinator import infer_depth_anything, save_depth_bundle


global gCancelNow
gCancelNow = False

global gCinter
gCinter = None

global gCurrentFile
gCurrentFile = ""


global jpeg_path
jpeg_path= ""
global image_index 
image_index = 0



# key +/- weight | file_name
# Allows spaces in key and file name
_ENTRY_RE = re.compile(r"^\s*(.+?)\s*([+-])\s*([-+]?\d*\.?\d+)\s*\|\s*(.+?)\s*$")


# Legacy descriptor parser kept for compatibility with older CinterDraw paths.
def parse_style_descriptor_with_file(desc: str) -> List[Tuple[str, str, float, str]]:
    """
    Input:
      "[photorealistic-0.7|sdxl_photorealistic_slider_v1-0.safetensors, AetherGhost+0.7|Aether_Ghost_v1.1_LoRA.safetensors]"
    Output:
      [(key, sign, weight, file_name), ...]
    """
    if not desc:
        return []

    s = desc.strip()
    if s.startswith("[") and s.endswith("]"):
        s = s[1:-1].strip()
    if not s:
        return []

    out: List[Tuple[str, str, float, str]] = []
    parts = [p.strip() for p in s.split(",") if p.strip()]

    for part in parts:
        m = _ENTRY_RE.match(part)
        if not m:
            continue

        key = m.group(1).strip()
        sign = m.group(2).strip()
        weight = float(m.group(3).strip())
        file_name = m.group(4).strip()

        # clamp weights
        if weight < 0.0:
            weight = 0.0
        if weight > 1.5:
            weight = 1.5

        if key and file_name:
            out.append((key, sign, weight, file_name))

    return out


# Legacy trigger-token injector; current runtime also implements this for centralized generation.
def maybe_inject_tokens(prompt: str, entries: List[Tuple[str, str, float, str]]) -> str:
    prompt = prompt or ""
    prompt_lc = prompt.lower()

    to_add = []
    for key, sign, _w, _fn in entries:
        if sign == "+" and key.lower() not in prompt_lc:
            to_add.append(key)

    if not to_add:
        return prompt

    return ", ".join(to_add) + ", " + prompt


# Legacy LoRA loader retained for older direct Diffusers paths.
def apply_style_loras_from_style_desc(pipe, style_desc: str, models_dir: str) -> Dict[str, object]:
    """
    Fully form-driven:
      - unload any previous LoRAs
      - load LoRAs referenced by file_name in style_desc
      - set adapters w/ weights
    """
    entries = parse_style_descriptor_with_file(style_desc)

    # full reset each request (true unload)
    if hasattr(pipe, "unload_lora_weights"):
        pipe.unload_lora_weights()

    adapter_names = []
    adapter_weights = []
    missing = []

    for key, _sign, weight, file_name in entries:
        lora_path = os.path.join(models_dir, file_name)

        if not os.path.exists(lora_path):
            missing.append({"key": key, "file_name": file_name, "reason": "file not found"})
            continue

        pipe.load_lora_weights(lora_path, adapter_name=key)
        adapter_names.append(key)
        adapter_weights.append(weight)

    if adapter_names:
        pipe.set_adapters(adapter_names, adapter_weights=adapter_weights)
    else:
        # if nothing loaded, ensure none active
        try:
            pipe.set_adapters([], adapter_weights=[])
        except Exception:
            if hasattr(pipe, "disable_lora"):
                pipe.disable_lora()

    return {
        "entries": entries,
        "active_adapters": adapter_names,
        "active_weights": adapter_weights,
        "missing": missing,
    }




# image = pipe(prompt=final_prompt, ...).images[0]

# Read Stable Diffusion parameters embedded in PNG metadata for debugging/reuse.
def get_ai_prompt_from_png(file_path):
    """
    Extracts AI generation parameters from a PNG file using the Pillow library.
    """
    try:
        with Image.open(file_path) as img:
            img.load() # Load the image to ensure PNG EXIF data is available
            metadata = img.info # The 'info' attribute is a dictionary containing metadata
            
            if "parameters" in metadata:
                print_log("--- AI Generation Parameters Found ---")
                print_log(metadata["parameters"])
                return metadata["parameters"]
            else:
                print_log("No 'parameters' key found in image metadata.")
                print_log("All available metadata:", metadata)
                return None
                
    except FileNotFoundError:
        print_log(f"Error: The file at '{file_path}' was not found.")
    except Exception as e:
        print_log(f"An error occurred: {e}")

from huggingface_hub import snapshot_download

# Convert local filesystem paths into file:// URLs for UI/plugin consumption.
def local_path_to_url(local_path):
    """
    Converts a local file path to a file:// URL.
    """
    # Normalize the path to handle different OS conventions and ensure it's absolute
    absolute_path = os.path.abspath(local_path)
    
    # Convert the local path to a URL-encoded path component
    url_path = pathname2url(absolute_path)
    
    # Join it with the 'file://' scheme to create the full URL
    file_url = urljoin('file:', url_path)
    return file_url

#handle command to chat - respond to text input

# Small wrapper that mimics form field objects expected by older Cinter code.
class _FormValue:
    # Function: __init__.
    def __init__(self, value):
        self.value = value

# Store JSON request fields in the legacy Cinter form shape.
def set_form(form: dict, key: str, value):
    form[key] = _FormValue(value)

    
# HTTP/bridge image-generation entry point; converts /image JSON query into Cinter form fields.
async def handleImageWebCommand(cinter, user_name):
  global gCinter
  global generateAudio
  global speakTextToFile
  gCinter = cinter
  import urllib
  
  offset = len("/image?")
  prompt1 = urllib.parse.unquote_plus(cinter.commandString[offset:])
  print_log("Image: " + prompt1)

  json_form= json.loads(prompt1)

  form = {}
  for key, value in json_form.items():
    set_form(form, key, value)
  cinter.form = form
  # print_log(f"{cinter.form }")
  print_log("prompt: " + cinter.form["prompt"].value)
  cinter.prompt = cinter.form["prompt"].value
  


  cinter.responseImagePath = await generate_image(cinter)

  print_log("Response to image " + str(cinter.responseImagePath))

  # speakTextToFile(8000, cinter.responseText,cinter.audioPath)
  if hasattr(cinter,"httpRequest") and os.path.exists(cinter.responseImagePath) and cinter.httpRequest is not None:
    cinter.httpRequest.send_response(200)
    cinter.httpRequest.send_header("Content-type", "text/plain")
    cinter.httpRequest.end_headers()
    cinter.httpRequest.wfile.write(bytes('%s\n' % str(os.path.basename(cinter.responseImagePath)), "utf-8"))

  if hasattr(cinter, "bridge"):
      cinter.bridge.update({"ok": True, "mime": "text/plain", "text": str(os.path.basename(cinter.responseImagePath))})

  return cinter


# Diffusers callback: decode latents every other step into Progress/Images/step_####.jpg.
def save_progress_images(pipe, step: int, timestep, callback_kwargs: dict):
    import os, torch
    import numpy as np
    from PIL import Image

    latents = callback_kwargs.get("latents")
    if latents is None:
        return callback_kwargs

    if step % 2 != 0:
        return callback_kwargs

    try:
        # Clone latents to avoid modifying the current generation process
        latents_to_decode = latents.detach().clone()

        # 1. Rescale latents (SDXL uses 0.13025, SD1.5/2.1 uses 0.18215)
        # Check pipe configuration for the specific scaling_factor
        scaling_factor = getattr(pipe.vae.config, "scaling_factor", 0.13025)
        latents_to_decode = latents_to_decode / scaling_factor

        with torch.no_grad():
            # 1. Ensure latents are Float32
            latents_to_decode = latents_to_decode.to(dtype=torch.float32)
            
            # 2. Force VAE to Float32 (crucial for SDXL to avoid NaNs)
            vae_orig_dtype = pipe.vae.dtype
            pipe.vae.to(dtype=torch.float32)

            # 3. Decode
            image_tensor = pipe.vae.decode(latents_to_decode).sample
            
            # 4. Revert VAE back to original dtype so generation isn't slowed down
            pipe.vae.to(dtype=vae_orig_dtype)

            # 5. Normalize and handle potential NaNs
            image_tensor = (image_tensor / 2 + 0.5).clamp(0, 1)
            
            # Replace any remaining NaNs with 0 to prevent the 'cast' error
            image_tensor = torch.nan_to_num(image_tensor)

            # 6. Convert to numpy
            image_numpy = image_tensor.cpu().permute(0, 2, 3, 1).float().numpy()
            
            # 7. Convert to PIL (using index 0)
            pil = Image.fromarray((image_numpy[0] * 255).astype(np.uint8))


        progress_folder_path = cinterforgeProgressImagesPath() # Ensure this function is defined
        os.makedirs(progress_folder_path, exist_ok=True)
        preview_path = os.path.join(progress_folder_path, f"step_{step:04d}.jpg")
        
        temporary = preview_path + '.tmp'
        pil.save(temporary, format='JPEG', quality=85)
        os.replace(temporary, preview_path)
        print(f"Progress image saved: {preview_path}")

    except Exception as e:
        print(f"save_progress_images failed at step {step}: {e}")

    return callback_kwargs




# Mark the global cancel flag and acknowledge the cancel request.
def handleCancelRequest(cinter):
  print_log("handleCancelRequest")
  global gCancelNow
  gCancelNow = True
  if hasattr(cinter,"httpRequest") and cinter.httpRequest is not None:
    cinter.httpRequest.send_response(200)
    cinter.httpRequest.send_header("Content-type", "text/plain")
    cinter.httpRequest.end_headers()
  
    data = bytes(cinter.commandString, 'utf-8')
    cinter.httpRequest.wfile.write(data)
  
  if hasattr(cinter, "bridge"):
    cinter.bridge.update({"ok": True, "mime": "text/plain", "text": cinter.commandString})

from urllib.parse import urlparse, parse_qs, unquote, urldefrag

# Serve progress, final, and card images from the paths expected by the existing frontend contract.
def handleAIImageRequest(cinter):
  # print_log("handleAIImageRequest " + cinter.commandString)

  # Split fragment explicitly (if any)
  url_no_frag, frag = urldefrag(cinter.commandString)

  parsed = urlparse(url_no_frag)
  params = parse_qs(parsed.query, keep_blank_values=True)

  explicit_folder = None
  jpg_file_name = None

  if "folder" in params and "file" in params:
      explicit_folder = unquote(params["folder"][0])
      jpg_file_name = unquote(params["file"][0])
  else:
      jpg_file_name = unquote(parsed.query)

  # If something upstream decoded %23 into '#', it ends up in frag.
  # Put it back onto the filename.
  if frag:
      # Only append if file param exists and it looks like it was cut
      if jpg_file_name is not None and "#" not in jpg_file_name:
          jpg_file_name = jpg_file_name + "#" + frag
          
    # Strip cache-busting query fragments accidentally attached to filename
  if jpg_file_name and "&" in jpg_file_name:
      jpg_file_name = jpg_file_name.split("&", 1)[0]

  # print_log("jpg_file_name: " + repr(jpg_file_name))
  # print_log("explicit_folder: " + repr(explicit_folder))

  #Plugin only
  if "current_path" in jpg_file_name:
    jpg_file_name = os.path.basename(jpeg_path)
    return_path = os.path.join(cinterforgeProgressImagesPath(), jpg_file_name)
    if hasattr(cinter,"httpRequest") and cinter.httpRequest is not None:
      cinter.httpRequest.send_response(200)
      cinter.httpRequest.send_header("Content-type", "text/plain")
      cinter.httpRequest.end_headers()
      data = bytes(return_path, 'utf-8')
      cinter.httpRequest.wfile.write(data)
    
    if hasattr(cinter, "bridge"):
        cinter.bridge.update({"ok": True, "mime": "text/plain", "text": return_path})
    return
  
  if "current_image" in jpg_file_name:
    print_log("current_image")
    jpg_file_name = "current_image.jpg" #filtered_files[len(filtered_files)-1]
    jpeg_path_p = os.path.join(cinterforgeProgressImagesPath(), jpg_file_name)
    data = None
    while not os.path.exists(jpeg_path_p):
      try:
        in_file = open(jpeg_path_p, "rb")
        data = in_file.read() 
        in_file.close()
      except Exception:
        print_log("progress waiting on: " + jpeg_path_p)
      time.sleep(1)
    

  elif explicit_folder:
    jpg_folder_name = explicit_folder
    jpeg_path_p = os.path.join(cinterforgeCardsPath(),explicit_folder,jpg_file_name)

  else:
    uci_name = jpg_file_name
    if uci_name.lower().endswith((".jpg", ".jpeg")):
      uci_name = os.path.splitext(uci_name)[0]
    jpg_folder_name = ""
    jpeg_path_p = os.path.join(cinterforgeCardStoragePathForUCI(uci_name), jpg_file_name)
  
  if hasattr(cinter,"ps_plugin_path") and cinter.ps_plugin_path != "" :
    ps_folder_path = os.path.join(cinter.ps_plugin_path, "Cards",jpg_folder_name)
    ps_path = os.path.join(ps_folder_path,jpg_file_name)
    print_log("Save: " + ps_path)
  
  
  # print_log("Load: " + jpeg_path_p)
  try:
    file_size = os.path.getsize(jpeg_path_p)
    range_header = cinter.httpRequest.headers.get("Range") if hasattr(cinter, "httpRequest") and cinter.httpRequest is not None else None
    start = 0
    end = file_size - 1
    status = 200

    if range_header:
      try:
        unit, range_spec = range_header.split("=", 1)
        if unit.strip().lower() != "bytes" or "," in range_spec:
          raise ValueError("unsupported byte range")
        start_text, end_text = range_spec.strip().split("-", 1)
        start = int(start_text) if start_text else 0
        requested_end = int(end_text) if end_text else file_size - 1
        if start < 0 or requested_end < start or start >= file_size:
          if hasattr(cinter, "httpRequest") and cinter.httpRequest is not None:
            cinter.httpRequest.send_response(416)
            cinter.httpRequest.send_header("Content-Range", f"bytes */{file_size}")
            cinter.httpRequest.end_headers()
          return
        end = min(requested_end, file_size - 1)
        status = 206
      except (TypeError, ValueError):
        if hasattr(cinter, "httpRequest") and cinter.httpRequest is not None:
          cinter.httpRequest.send_error(400, "Invalid Range header")
        return

    with open(jpeg_path_p, "rb") as in_file:
      in_file.seek(start)
      data = in_file.read(end - start + 1)

    if hasattr(cinter,"ps_plugin_path") and cinter.ps_plugin_path != "" and status == 200:
      os.makedirs(ps_folder_path, exist_ok=True)
      with open(ps_path, "wb") as file: file.write(data)

    if hasattr(cinter,"httpRequest") and cinter.httpRequest is not None:
      cinter.httpRequest.send_response(status)
      cinter.httpRequest.send_header("Content-type", "image/jpeg")
      cinter.httpRequest.send_header("Accept-Ranges", "bytes")
      cinter.httpRequest.send_header("Content-Length", str(len(data)))
      if status == 206:
        cinter.httpRequest.send_header("Content-Range", f"bytes {start}-{end}/{file_size}")
      cinter.httpRequest.end_headers()
      cinter.httpRequest.wfile.write(data)
    if hasattr(cinter, "bridge"):
        import base64
        cinter.bridge.update({
            "ok": True,
            "mime": "image/jpeg",
            "b64": base64.b64encode(data).decode("ascii"),
            "offset": start,
            "length": len(data),
            "total_size": file_size
        })
  except Exception:
    if hasattr(cinter,"httpRequest") and cinter.httpRequest is not None:
      cinter.httpRequest.send_response(404)
      cinter.httpRequest.send_header("Content-type", "text/plain")
      cinter.httpRequest.end_headers()
      data = bytes(os.path.basename(jpeg_path), 'utf-8')
      cinter.httpRequest.wfile.write(data)
    if hasattr(cinter, "bridge"):
        cinter.bridge.update({"ok": True, "mime": "text/plain", "text": os.path.basename(jpeg_path)})
    

# Optional RealESRGAN upscale pass; generate_image now treats this as best-effort.
def upscaleImage(cinter, output_path, im1):
  import sys
  import types

  # # Create a module for `torchvision.transforms.functional_tensor`
  # functional_tensor = types.ModuleType("torchvision.transforms.functional_tensor")
  # functional_tensor.rgb_to_grayscale = rgb_to_grayscale


  # Mac workaround
  # # Add this module to sys.modules so other imports can access it
  # sys.modules["torchvision.transforms.functional_tensor"] = functional_tensor
  import torchvision.transforms.functional as F
  import types, sys

  m = types.ModuleType("torchvision.transforms.functional_tensor")
  m.rgb_to_grayscale = F.rgb_to_grayscale
  sys.modules["torchvision.transforms.functional_tensor"] = m

  import cv2
  import numpy as np
  from basicsr.archs.rrdbnet_arch import RRDBNet
  from realesrgan import RealESRGANer

  # Load the pre-trained model
  # You might need to download the model weights (e.g., RealESRGAN_x4plus.pth)
  # from the Real-ESRGAN GitHub repository and place it in your working directory,
  # or the library will attempt to download it automatically.

  # Plugins installs this exact authored weight under Models/Downloaded.
  model_path = cinterforgeDLCAssetPath("Downloaded/realesrgan-x4plus/RealESRGAN_x4plus.pth")
  if not os.path.isfile(model_path):
    raise FileNotFoundError(f"Required RealESRGAN upscaler model not found: {model_path}")

  model = RRDBNet(num_in_ch=3, num_out_ch=3, num_feat=64, num_block=23, num_grow_ch=32, scale=4)
  print_log(f"upscaleImage RealESRGAN model path: {model_path}")

  device = None
  half = False
  if has_nvidia_gpu():
    device = torch.device("cuda")
    half = True
  elif hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
    # Try Apple Silicon MPS for the interactive Forge imaging path.  Older
    # PyTorch/basicSR builds can still hit unsupported MPS convolution variants,
    # so the enhance call below falls back to CPU once with a clear log.
    device = torch.device("mps")
    half = False
  else:
    device = torch.device("cpu")
    half = False

  def _tile_for_device(selected_device):
    if selected_device.type == "cuda":
      return 0
    # MPS and CPU both benefit from tiling here: MPS avoids large transient
    # allocations, and CPU avoids huge full-frame convolution buffers.
    return 128

  def _make_upsampler(selected_device, selected_half):
    selected_tile = _tile_for_device(selected_device)
    print_log(f"upscaleImage RealESRGAN device={selected_device} half={selected_half} tile={selected_tile}")
    print_log("upscaleImage RealESRGAN initializing upsampler")
    runner = RealESRGANer(
        device=selected_device,
        scale=4,
        model_path=model_path,
        model=model,
        tile=selected_tile,
        tile_pad=10,
        pre_pad=0,
        half=selected_half
    )
    print_log("upscaleImage RealESRGAN upsampler initialized")
    return runner

  upsampler = _make_upsampler(device, half)

  # Load the input image
  # img = cv2.imread(path, cv2.IMREAD_UNCHANGED)
  numpy_image_rgb = np.array(im1)

  # 3. Convert the color space from RGB to BGR for OpenCV
  img = cv2.cvtColor(numpy_image_rgb, cv2.COLOR_RGB2BGR)

  print_log(f"upscaleImage input shape={getattr(img, 'shape', None)} output_path={output_path}")
  try:
    print_log("upscaleImage RealESRGAN enhance starting")
    output, _ = upsampler.enhance(img, outscale=4)
    print_log(f"upscaleImage RealESRGAN enhance complete output_shape={getattr(output, 'shape', None)}")
  except Exception as exc:
     if device.type == "mps":
       print_log(f"upscaleImage RealESRGAN MPS failed, retrying on CPU: {exc!r}")
       device = torch.device("cpu")
       half = False
       upsampler = _make_upsampler(device, half)
       try:
         print_log("upscaleImage RealESRGAN CPU fallback enhance starting")
         output, _ = upsampler.enhance(img, outscale=4)
         print_log(f"upscaleImage RealESRGAN CPU fallback enhance complete output_shape={getattr(output, 'shape', None)}")
       except Exception as fallback_exc:
         print_log(f"upscaleImage CPU fallback failed: {fallback_exc!r}")
         raise
     else:
       print_log(f"upscaleImage failed: {exc!r}")
       raise

  if os.path.exists(output_path):
    os.remove(output_path)
  if output is None:
    raise RuntimeError("upscaleImage produced no output")
  ok = cv2.imwrite(output_path, output)
  print_log(f"upscaleImage wrote output ok={ok} path={output_path}")
  if not ok:
    raise RuntimeError(f"upscaleImage failed to write {output_path}")
  
  
  
  # print_log("save " + out_path)



def is_panorama_request(request) -> bool:
    try:
        extra = getattr(request, "extra", {}) or {}
        if str(extra.get("workflow_runtime") or "").strip().lower() == "cubemap-panorama":
            return True
        if str(extra.get("workflow_model_id") or "").strip() == "cinterforge-cubemap-panorama":
            return True
    except Exception:
        pass
    return False


def save_high_res_panorama_current_image(image, output_path: str, target_width: int = 8192) -> str:
    """Publish a high-resolution panorama deterministically before Forge save.

    Interactive panorama cards need the largest reliable 2:1 image embedded in
    the saved card payload.  RealESRGAN on macOS CPU is too slow for 2K panoramas
    and MPS does not support required convolutions, so pano completion uses a
    deterministic high-quality Lanczos resize. This is not a fallback or guess:
    cubemap-panorama workflow output is declared 2:1 and the card must not be
    published until this high-res JPEG exists.
    """
    if image is None:
        raise RuntimeError("save_high_res_panorama_current_image requires an image")

    src = image.convert("RGB")
    width, height = src.size
    if width <= 0 or height <= 0:
        raise RuntimeError(f"Invalid panorama image size: {width}x{height}")

    target_width = int(target_width or 8192)
    if target_width < width:
        target_width = width

    # Preserve exact source aspect. For current pano workflow this should be 2:1,
    # producing 8192x4096 from 2048x1024.
    target_height = max(1, round(target_width * height / width))

    print_log(f"Panorama high-res publish starting: {width}x{height} -> {target_width}x{target_height}")
    high = src.resize((target_width, target_height), Image.Resampling.LANCZOS)

    temp_path = output_path + ".tmp.jpg"
    high.save(temp_path, quality=95, subsampling=0, optimize=True)
    os.replace(temp_path, output_path)
    print_log(f"Panorama high-res current_image.jpg written: {output_path} size={target_width}x{target_height}")
    return output_path

# Experimental ControlNet upscale example retained for developer testing.
async def controlNetExample(cinter, path):
    import torch
    #    pip install git+https://github.com/huggingface/diffusers.git
    from diffusers.utils import load_image
    from diffusers import FluxControlNetModel
    from diffusers import FluxTransformer2DModel
    from diffusers.pipelines import FluxControlNetPipeline

    conrolnet_folder =  cinterforgeDLCInstallPath()
    os.makedirs(conrolnet_folder, exist_ok=True)
    conrolnet_path = os.path.realpath(os.path.join(conrolnet_folder,"Flux.1-dev-Controlnet-Upscaler"))
    print_log(f"Loading controlnet model...{conrolnet_path}")

    if not os.path.exists(conrolnet_path):
      print_log("Downloading model...")
      if hasattr(cinter,"discord_command") and cinter.discord_command:
        await cinter.discord_context.send(f"{cinter.machineName}: Model missing - Downloading Stable Diffusion Model from: jasperai/Flux.1-dev-Controlnet-Upscaler")
      snapshot_download(repo_id="jasperai/Flux.1-dev-Controlnet-Upscaler", local_dir=conrolnet_path)

    model_folder =  cinterforgeDLCInstallPath()
    os.makedirs(model_folder, exist_ok=True)
    model_path =  os.path.realpath(os.path.join(model_folder,"FLUX.1-dev"))
    print_log(f"Loading model...{model_path}")

    if not os.path.exists(model_path):
      print_log("Downloading model...")
      if hasattr(cinter,"discord_command") and cinter.discord_command:
        await cinter.discord_context.send(f"{cinter.machineName}: Model missing - Downloading Stable Diffusion Model from: black-forest-labs/FLUX.1-dev")
      snapshot_download(repo_id="black-forest-labs/FLUX.1-dev", local_dir=model_path)

    # Load pipeline
    controlnet = FluxControlNetModel.from_pretrained(
      conrolnet_path,
      torch_dtype=torch.bfloat16
    )
    pipe = FluxControlNetPipeline.from_pretrained(
      model_path,
      controlnet=controlnet,
      torch_dtype=torch.bfloat16
    )
   
    if platform == "darwin":
      pipe.to("mps")
    elif has_nvidia_gpu():
      pipe.to("cuda") # Use GPU if available
    else:
      pipe.to("cpu")


    # Load a control image
    control_image = load_image(path)

    w, h = control_image.size

    # Upscale x4
    control_image = control_image.resize((w * 4, h * 4))

    image = pipe(
        prompt="Add extreme realsitic (details and texture) throught the image.  Create detailed texture on human skin in the picture. ", 
        control_image=control_image,
        controlnet_conditioning_scale=0.4,
        num_inference_steps=10, 
        match_amount=6,
        height=control_image.size[1],
        width=control_image.size[0]
    ).images[0]


    return image


# Utility for dimensions that need to align to model stride multiples.
def round_to_multiple(x, m=8):
    return (x // m) * m

# Legacy source-image preparation helper retained for older direct code paths.
def prepare_init_image(path, target_w, target_h):
    from PIL import Image, ImageOps
    print_log(f"Prepared init image trying: {path}")
    img = Image.open(path)
    print_log(f"Prepared init image opened: {img.width}x{img.height}")

    img = img.convert("RGB")  # fixes iPhone rotation etc.
    print_log(f"Prepared init image convert: {img.width}x{img.height}")


    # target_w = round_to_multiple(target_w, 8)
    # target_h = round_to_multiple(target_h, 8)

    # Scale to fit inside target while preserving aspect ratio
    print_log(f"Prepared init image targeting: {target_w}x{target_w}")
    img.thumbnail((target_w, target_h), Image.LANCZOS)
    print_log(f"Prepared init image thumbnailed: {img.width}x{img.height}")

    # Pad to exact size (no stretch)
    canvas = Image.new("RGB", (target_w, target_h), (0, 0, 0))
    x = (target_w - img.width) // 2
    y = (target_h - img.height) // 2
    canvas.paste(img, (x, y))
    return canvas




def _form_string_value(form: dict, *keys: str) -> str:
    """Read a string from the legacy Cinter form object shape."""
    for key in keys:
        if key in form:
            value = getattr(form[key], "value", form[key])
            text = str(value if value is not None else "").strip()
            if text:
                return text
    return ""


def _selected_imaging_operation(form: dict) -> str:
    """Return the explicit one-step source-image operation requested by AICTRL."""
    op = _form_string_value(form, "imaging_operation", "image_operation", "operation_kind").lower()
    model_id = _form_string_value(form, "model_id", "sd_model_id").lower()
    runtime = _form_string_value(form, "model_runtime").lower()
    family = _form_string_value(form, "model_family").lower()
    text = " ".join([op, model_id, runtime, family])
    if "rembg" in text or "remove-background" in text or "remove_background" in text:
        return "rembg"
    if "realesr" in text or "upscale" in text or "increase-resolution" in text or "increase_resolution" in text:
        return "realesr-upscale"
    if "depth-anything" in text or ("depth" in text and "control" not in text):
        return "depth-anything-medium"
    return ""


def _resolve_source_image_for_operation(form: dict) -> str:
    """Resolve the source image used by one-step imaging operations."""
    value = _form_string_value(
        form,
        "source_image_uri",
        "source-image-uri",
        "source_image_id",
        "source-image-id",
        "init_image",
        "image_url",
    )
    if not value:
        raise ValueError("AI image operation requires source_image_uri/source_image_id.")
    value = value.replace("\\", "/").strip()
    if value.startswith("file://"):
        from urllib.parse import urlparse, unquote
        value = unquote(urlparse(value).path)
    if value.startswith("http://") or value.startswith("https://") or value.startswith("data:") or value.startswith("blob:"):
        raise ValueError(f"AI image operation source must be a local scan asset, not a remote/blob URI: {value[:80]}")
    if os.path.isabs(value):
        path = value
    else:
        rel_value = value.lstrip("/")
        marker = "Scans/"
        if marker.lower() in rel_value.lower():
            idx = rel_value.lower().rfind(marker.lower())
            rel_value = rel_value[idx + len(marker):]
        path = os.path.join(cinterforgeScansPath(), rel_value)
    path = os.path.realpath(path)
    if not os.path.isfile(path):
        raise FileNotFoundError(f"AI image operation source not found: {path}")
    return path


class StaleImageOperationCanceled(RuntimeError):
    pass


def _progress_run_token(form: dict) -> str:
    return _form_string_value(form, "progress_run_token", "progress-token", "image_job_token", "image-job-token").strip()


def _assert_active_progress_token(form: dict, progress_dir: str, where: str = "") -> None:
    token = _progress_run_token(form)
    if not token:
        return
    token_path = os.path.join(progress_dir, "active_image_job.token")
    try:
        active = ""
        if os.path.isfile(token_path):
            with open(token_path, "r", encoding="utf-8") as f:
                active = f.read().strip()
        if active and active != token:
            raise StaleImageOperationCanceled(f"stale image operation canceled before writing progress ({where}); token={token} active={active}")
    except StaleImageOperationCanceled:
        raise
    except Exception as exc:
        print_log(f"[CinterDraw] active progress token check failed at {where}: {exc!r}")


def _atomic_replace_file(temp_path: str, final_path: str) -> str:
    """Publish a generated progress image only after all bytes are written.

    The browser polls fixed names such as current_image.jpg/current_image.png.
    Writing those names directly creates a race where /aistep can serve a
    partial PNG/JPEG and later save fails with "image file is truncated".
    """
    os.makedirs(os.path.dirname(final_path), exist_ok=True)
    os.replace(temp_path, final_path)
    return final_path


def _save_jpeg_preview(image: Image.Image, path: str, quality: int = 95) -> str:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    image = ImageOps.exif_transpose(image).convert("RGB")
    temp = path + ".tmp.jpg"
    try:
        if os.path.isfile(temp):
            os.remove(temp)
    except Exception:
        pass
    image.save(temp, quality=quality)
    return _atomic_replace_file(temp, path)


def _save_png_atomic(image: Image.Image, path: str) -> str:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    temp = path + ".tmp.png"
    try:
        if os.path.isfile(temp):
            os.remove(temp)
    except Exception:
        pass
    image.save(temp)
    return _atomic_replace_file(temp, path)


def _copy_file_atomic(src_path: str, final_path: str) -> str:
    os.makedirs(os.path.dirname(final_path), exist_ok=True)
    temp = final_path + ".tmp" + os.path.splitext(final_path)[1]
    try:
        if os.path.isfile(temp):
            os.remove(temp)
    except Exception:
        pass
    shutil.copyfile(src_path, temp)
    return _atomic_replace_file(temp, final_path)


def _flatten_rgba_preview(image: Image.Image, background=(255, 255, 255)) -> Image.Image:
    rgba = ImageOps.exif_transpose(image).convert("RGBA")
    bg = Image.new("RGBA", rgba.size, background + (255,))
    bg.alpha_composite(rgba)
    return bg.convert("RGB")


def _run_one_step_image_operation(cinter, form: dict, progress_dir: str) -> str | None:
    """Run AICTRL source-image operations without entering the SD generation loop."""
    operation = _selected_imaging_operation(form)
    if not operation:
        return None

    source_path = _resolve_source_image_for_operation(form)
    print_log(f"[CinterDraw] one-step image operation starting: operation={operation} source={source_path} token={_progress_run_token(form)}")
    _assert_active_progress_token(form, progress_dir, "start")
    source = ImageOps.exif_transpose(Image.open(source_path))
    _assert_active_progress_token(form, progress_dir, "after-source-load")
    step_preview = os.path.join(progress_dir, "step_0000.jpg")
    _save_jpeg_preview(source, step_preview)

    if operation == "depth-anything-medium":
        depth, info = infer_depth_anything(source.convert("RGB"), None)
        _assert_active_progress_token(form, progress_dir, "after-depth")
        if depth is None:
            raise RuntimeError("Depth Anything did not produce a depth map. Check Imaging DLC install.")
        saved = save_depth_bundle(
            depth,
            os.path.join(progress_dir, "current_image_depth"),
            preview_name="current_image_depth_preview.jpg",
        )
        current = os.path.join(progress_dir, "current_image.jpg")
        _copy_file_atomic(saved["preview_jpg"], current)
        print_log(
            "[CinterDraw] depth operation complete: "
            + f"current={current} uint16={saved.get('uint16_png', '')} float={saved.get('float32_npy', '')}"
        )
        return current

    if operation == "realesr-upscale":
        current = os.path.join(progress_dir, "current_image.jpg")
        temp = current + ".tmp.jpg"
        upscaleImage(cinter, temp, source.convert("RGB"))
        _assert_active_progress_token(form, progress_dir, "after-upscale")
        if not os.path.isfile(temp):
            raise RuntimeError(f"RealESRGAN operation did not write output: {temp}")
        os.replace(temp, current)
        print_log(f"[CinterDraw] upscale operation complete: current={current}")
        return current

    if operation == "rembg":
        try:
            from rembg import remove
        except Exception as exc:
            raise RuntimeError(f"rembg is not available. Check Imaging DLC/Python install: {exc}") from exc
        rgba = remove(source.convert("RGBA")).convert("RGBA")
        _assert_active_progress_token(form, progress_dir, "after-rembg")
        current_png = os.path.join(progress_dir, "current_image.png")
        _save_png_atomic(rgba, current_png)
        # Provide a JPEG preview for older polling/UI surfaces while keeping the
        # final current_image endpoint on PNG alpha via CinterFileIO.
        _save_jpeg_preview(_flatten_rgba_preview(rgba), os.path.join(progress_dir, "current_image.jpg"))
        print_log(f"[CinterDraw] rembg operation complete: current_png={current_png}")
        return current_png

    raise ValueError(f"Unknown AI image operation: {operation}")

def _write_current_image_depth_assets(progress_dir: str, generated_image: Image.Image, request: CinterImageRequest) -> None:
    """Generate AI Control depth sidecars before the upscale publishes current_image.jpg."""
    try:
        depth, info = infer_depth_anything(generated_image, request)
        if depth is None:
            print_log("[CinterDraw] Depth Anything did not produce a depth map; continuing without depth asset")
            return

        saved = save_depth_bundle(
            depth,
            os.path.join(progress_dir, "current_image_depth"),
            preview_name="current_image_depth_preview.jpg",
        )
        print_log(
            "[CinterDraw] generated depth sidecars: "
            + f"uint16={saved.get('uint16_png', '')} preview={saved.get('preview_jpg', '')}"
        )
    except Exception as exc:
        # Depth is an auxiliary card asset.  Generation should not fail because
        # the optional depth model or sidecar write failed.
        print_log(f"[CinterDraw] depth asset generation failed; continuing without depth asset: {exc!r}")

# Set deterministic seeds for torch/cuda/numpy.
def set_seed(seed):
    torch.manual_seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)
    np.random.seed(seed)
    # You might also need to set the seed for the 'random' module if it's used elsewhere
    # import random
    # random.seed(seed)

# Main image generation orchestration: progress reset, runtime dispatch, output files, optional upscale.
async def generate_image(cinter):
    """
    Generate an image using the model selected by Forge/AICTRL.

    Runtime-specific work now lives in CinterAIRuntime:
      - Diffusers / safetensors / baked Diffusers
      - ONNX / DirectML-capable Optimum runtimes
      - future runtimes without growing this function

    This function owns the legacy Cinter plumbing:
      - form parsing via CinterImageRequest
      - progress folder reset
      - current_image/current_image_original outputs
      - per-request JSON settings dump
      - optional Discord file post
      - RealESRGAN upscale pass
    """
    import os
    import shutil
    import discord

    global jpeg_path
    global gCinter
    global image_index
    global gCancelNow

    gCancelNow = False
    image_index = 0
    gCinter = cinter

    form = getattr(cinter, "form", {}) or {}
    uci = getattr(form.get('uci'), 'value', '') if 'uci' in form else ''

    progress_folder_path = cinterforgeProgressImagesPath()
    os.makedirs(progress_folder_path, exist_ok=True)

    jpeg_folder_path = cinterforgeProgressImagesPath()
    if os.path.exists(jpeg_folder_path):
       shutil.rmtree(jpeg_folder_path)
    os.makedirs(jpeg_folder_path, exist_ok=True)

    file_name = "current_image.jpg"
    file_name2 = "current_image_original.jpg"
    json_name = (uci or "current_image") + ".json"

    jpeg_path = os.path.join(jpeg_folder_path, file_name)
    jpeg2_path = os.path.join(jpeg_folder_path, file_name2)
    json_path = os.path.join(jpeg_folder_path, json_name)

    # Write settings exactly as received so UI/server mismatches are visible.
    print_log("Writing settings to: " + json_path)
    with open(json_path, 'w', encoding='utf-8') as f:
        f.write("{\n")
        first = True
        for field in form.keys():
            field_item = getattr(form[field], 'value', form[field])
            print_log(f"{field} = {field_item}")
            if not first:
                f.write(",\n")
            first = False
            safe_value = str(field_item).replace('\\', '\\\\').replace('"', '\\"')
            f.write(f"\t\"{field}\": \"{safe_value}\"")
        f.write("\n}\n")

    try:
        imaging_result = _run_one_step_image_operation(cinter, form, jpeg_folder_path)
    except StaleImageOperationCanceled as exc:
        print_log(f"[CinterDraw] one-step image operation canceled as stale: {exc}")
        return os.path.join(jpeg_folder_path, "current_image.jpg")
    if imaging_result:
        return imaging_result
    if _selected_imaging_operation(form):
        raise RuntimeError("AI image operation was selected but did not produce an output; refusing to fall through to SD generation.")

    cancel_event = getattr(cinter, 'generation_cancel_event', None)
    step_report = getattr(cinter, 'generation_step', None)
    phase_report = getattr(cinter, 'generation_phase', lambda phase: None)
    def check_cancel():
        if cancel_event is not None and cancel_event.is_set():
            raise InterruptedError('Image generation cancelled')
    def progress(pipe, step, timestep, callback_kwargs):
        check_cancel()
        result = save_progress_images(pipe, step, timestep, callback_kwargs)
        if step_report is not None:
            step_report(step + 1)
        return result
    check_cancel()
    request = CinterImageRequest.from_cinter(cinter, callback_on_step_end=progress)
    print_log(
        "Image runtime selection: "
        + f"runtime={request.model_runtime}, family={request.model_family}, "
        + f"id={request.model_id}, path={request.load_path()}"
    )

    image = None
    try:
        image = CinterAIRuntime.generate_image(request)
        check_cancel()
        if image is None:
            raise RuntimeError("CinterAIRuntime returned no image")

        print_log("Saving generated image")
        temp_path = jpeg_path + "temp.jpg"
        image.save(jpeg2_path)
        print_log(f"Saved original image: {jpeg2_path}")

        if hasattr(cinter, "discord_context") and hasattr(cinter, "discord_command") and cinter.discord_command:
            await cinter.discord_context.send(file=discord.File(jpeg2_path))

        # Frontend contract: current_image.jpg means generation is complete.
        # Do not publish current_image.jpg until the required final-resolution
        # image exists. Panorama workflows must embed an 8K 2:1 JPEG in the card
        # payload, so they use deterministic high-quality resize here instead of
        # entering the slow/unsupported RealESRGAN CPU/MPS path.
        if is_panorama_request(request):
            save_high_res_panorama_current_image(image, jpeg_path, 8192)
        else:
            # Generate depth from the raw model output before RealESRGAN changes
            # resolution.  Forge posts these files as normal card assets on save.
            phase_report("Generating depth")
            _write_current_image_depth_assets(jpeg_folder_path, image, request)

            # Frontend/save contract for every AI generation mode:
            # current_image.jpg is the save-ready image.  Do not publish it until
            # the required high-resolution/upscaled image exists.  If upscaling
            # fails, leave current_image.jpg absent and raise so Forge keeps
            # waiting/fails explicitly instead of saving a low-res card payload.
            try:
                phase_report("Upscaling image")
                print_log("Upscale starting before publishing current_image.jpg")
                upscaleImage(cinter, temp_path, image)
                if not os.path.exists(temp_path):
                    raise RuntimeError(f"Upscale completed without writing temp output: {temp_path}")
                check_cancel()
                os.replace(temp_path, jpeg_path)
                print_log(f"Saved current image upscaled: {jpeg_path}")
            except Exception as exc:
                print_log(f"Upscale failed; current_image.jpg will not be published: {exc!r}")
                try:
                    if os.path.exists(temp_path):
                        os.remove(temp_path)
                except Exception:
                    pass
                try:
                    if os.path.exists(jpeg_path):
                        os.remove(jpeg_path)
                except Exception:
                    pass
                raise RuntimeError(f"Required upscale failed before current_image publish: {exc}") from exc

        cinter.prompt = request.prompt
        return jpeg_path
    finally:
        image = None

# Registry/Discord filter so commands only run on their intended machine.
def isCorrectMachine(cinter, params):
   print_log("isCorrectMachine called: " + params)
   if(cinter.machineName in params):
      return True
   return False
   
# Discord image command router.
async def handleImageDiscordCommand(cinter):
  try:
    # print_log("Processing prompt " + cinter.commandString)
    questionIndex = cinter.commandString.index("?")
    command = cinter.commandString[0:questionIndex]
    cinter.params = cinter.commandString[(questionIndex+1):]
    regParamStart = len(command) + 2
    regParamString = cinter.params[regParamStart:]

    #registry commands must specify a machine
    if isCorrectMachine(cinter, regParamString) == False:
      return

    # CinterRegistry
    if command == "image_gen":
      await generate_image_from_text(cinter)
  except Exception as e:
    pass
    print_log(str(e))

#Registry command entry points
   
# Discord registry image generation helper.
async def generate_image_from_text(cinter):
    questionIndex = cinter.commandString.index("?")
    command = cinter.commandString[0:questionIndex]
    params = cinter.params
    regParamStart = len(command) + 2
    regParamString = params[regParamStart:]
    print_log(regParamString)
    paramArray = regParamString.split(', ')
    if hasattr(cinter,"discord_context"):
      await cinter.discord_context.send(f"{cinter.machineName}: Generating Image: " + paramArray[0].strip())
    image_path = await generate_image(cinter)
    if hasattr(cinter,"discord_context"):
      await cinter.discord_context.send(f"{cinter.machineName}: Image Generated: {image_path}")


