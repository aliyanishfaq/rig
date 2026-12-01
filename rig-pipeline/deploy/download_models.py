"""Bake only the public pinned inference weights into the runtime image."""
import os
os.environ['TORCH_HOME'] = '/opt/models/torch'
os.environ['HF_HOME'] = '/opt/models/huggingface'
from torchvision.models.detection import MaskRCNN_ResNet50_FPN_V2_Weights
from huggingface_hub import snapshot_download
MaskRCNN_ResNet50_FPN_V2_Weights.COCO_V1.get_state_dict(progress=False, check_hash=True)
snapshot_download('google/siglip-base-patch16-224', revision='7fd15f0689c79d79e38b1c2e2e2370a7bf2761ed',
                  allow_patterns=['*.json', '*.safetensors', 'spiece.model'])
