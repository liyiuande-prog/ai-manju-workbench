// Derived from workflows/qwenimage2k.json; keep source nodes unchanged.
window.MANJU_QWEN_TEMPLATE = {
  "1": {
    "class_type": "UNETLoader",
    "inputs": {
      "unet_name": "qwen_image_2.1_int8_convrot.safetensors",
      "weight_dtype": "default"
    }
  },
  "2": {
    "class_type": "CLIPLoader",
    "inputs": {
      "clip_name": "qwen3vl_8b_int8_convrot.safetensors",
      "type": "qwen_image",
      "device": "default"
    }
  },
  "3": {
    "class_type": "VAELoader",
    "inputs": {
      "vae_name": "qwen_image_2.1_vae_bf16.safetensors"
    }
  },
  "4": {
    "class_type": "QwenImage21Cache",
    "inputs": {
      "model": [
        "1",
        0
      ],
      "device": "auto",
      "dtype": "int8"
    }
  },
  "21": {
    "class_type": "ModelAttentionBackend",
    "inputs": {
      "model": [
        "4",
        0
      ],
      "attention": "comfy kitchen attention"
    }
  },
  "22": {
    "class_type": "EasyCache",
    "inputs": {
      "model": [
        "21",
        0
      ],
      "reuse_threshold": 0.14,
      "start_percent": 0.15,
      "end_percent": 0.95,
      "verbose": false
    }
  },
  "23": {
    "class_type": "ComfySwitchNode",
    "inputs": {
      "on_false": [
        "22",
        0
      ],
      "on_true": [
        "21",
        0
      ],
      "switch": [
        "8",
        0
      ]
    }
  },
  "24": {
    "class_type": "PrimitiveBoolean",
    "inputs": {
      "value": true
    }
  },
  "25": {
    "class_type": "PrimitiveFloat",
    "inputs": {
      "value": 3.52
    }
  },
  "26": {
    "class_type": "PrimitiveFloat",
    "inputs": {
      "value": 1
    }
  },
  "27": {
    "class_type": "ComfySwitchNode",
    "inputs": {
      "on_false": [
        "25",
        0
      ],
      "on_true": [
        "26",
        0
      ],
      "switch": [
        "24",
        0
      ]
    }
  },
  "6": {
    "class_type": "PrimitiveInt",
    "inputs": {
      "value": 1
    }
  },
  "5": {
    "class_type": "ResolutionSelector",
    "inputs": {
      "aspect_ratio": "16:9 (Widescreen)",
      "megapixels": [
        "27",
        0
      ],
      "multiple": 32
    }
  },
  "7": {
    "class_type": "EmptyLatentImage",
    "inputs": {
      "width": [
        "5",
        0
      ],
      "height": [
        "5",
        1
      ],
      "batch_size": [
        "6",
        0
      ]
    }
  },
  "8": {
    "class_type": "PrimitiveBoolean",
    "inputs": {
      "value": false
    }
  },
  "9": {
    "class_type": "PrimitiveStringMultiline",
    "inputs": {
      "value": "16:9横版男性角色四视图，高精度3D半写实国漫风，精致BJD人偶建模质感，降低真人皮肤纹理，强化立体骨相、CG发丝与冷冽攻击感。浅灰色渐变影棚背景，左侧为同一男性的大幅正脸特写，端正直视镜头，完整展示面部、妆容、发型、肩颈及上胸部；右侧依次并列同一人物正面全身、标准侧面全身、背面全身，人物身份、五官、妆容、发型、服装、材质及配饰完全一致，正面双手自然下垂，完整露出鞋履。\n年轻冷感美少年，约19—23岁，身高220cm，准确九头身模特比例，小头、长颈、窄腰、超长腿，身材纤细修长，薄肌体型，穿衣显瘦、身体具有自然力量感。深邃立体建模五官，清晰锐利下颌线，锋利狭长眉眼，冷冽淡漠眼神，高挺窄直鼻梁，湿润自然蜜桃杏色薄唇，冷调象牙白无瑕肌肤。高颅顶黑色或深棕色蓬松碎发，凌乱空气感、轻微湿发束感，发型年轻时髦。\n服装为当代都市青年轻奢高定，融合痞帅校园、暗黑街头、精英西装与皮革元素；使用黑色、深蓝、烟灰、深棕、低饱和色系。采用提花面料、羊毛、真丝、麂皮、哑光皮革等高级材质，通过双层衣领、错位门襟、精细拼接、立体裁片、背部育克、暗褶与调节袢增加设计感。搭配高腰垂坠阔腿裤、宽松长裤、厚底德比鞋或高级休闲鞋，服装拉长腿线，不压身高。配饰简洁男性化，可使用腕表、戒指、领带夹、金属扣件或细框眼镜，不佩戴耳钉、耳环、耳骨夹，不使用女性化首饰。\n侧逆光、暖白轮廓光、柔和面部主光、体积光、发丝光及肩颈轮廓光，皮肤高光自然，地面柔和阴影；85mm人像镜头，f/2.0浅景深，8K高清，电影级商业影棚布光，高级时装大片质感。避免真人感、塑料皮肤、大头娃娃、头部过大、身体过短、腿短、比例失调、紧身裤、廉价服装、普通基础款、未来制服、奇幻礼服、过度女性化、品牌标识、文字、水印及多余人物。"
    }
  },
  "28": {
    "class_type": "CLIPTextEncode",
    "inputs": {
      "clip": [
        "2",
        0
      ],
      "text": [
        "9",
        0
      ]
    }
  },
  "29": {
    "class_type": "ConditioningZeroOut",
    "inputs": {
      "conditioning": [
        "28",
        0
      ]
    }
  },
  "12": {
    "class_type": "RandomNoise",
    "inputs": {
      "noise_seed": 179802596185480
    }
  },
  "13": {
    "class_type": "CFGGuider",
    "inputs": {
      "model": [
        "23",
        0
      ],
      "positive": [
        "28",
        0
      ],
      "negative": [
        "29",
        0
      ],
      "cfg": 1
    }
  },
  "14": {
    "class_type": "KSamplerSelect",
    "inputs": {
      "sampler_name": "res_multistep"
    }
  },
  "15": {
    "class_type": "ManualSigmas",
    "inputs": {
      "sigmas": "1.0, 0.978453, 0.95418, 0.926626, 0.89508, 0.845148, 0.704534, 0.414568, 0"
    }
  },
  "16": {
    "class_type": "BasicScheduler",
    "inputs": {
      "model": [
        "23",
        0
      ],
      "scheduler": "simple",
      "steps": 18,
      "denoise": 1
    }
  },
  "17": {
    "class_type": "ComfySwitchNode",
    "inputs": {
      "on_false": [
        "16",
        0
      ],
      "on_true": [
        "15",
        0
      ],
      "switch": [
        "8",
        0
      ]
    }
  },
  "18": {
    "class_type": "SamplerCustomAdvanced",
    "inputs": {
      "noise": [
        "12",
        0
      ],
      "guider": [
        "13",
        0
      ],
      "sampler": [
        "14",
        0
      ],
      "sigmas": [
        "17",
        0
      ],
      "latent_image": [
        "7",
        0
      ]
    }
  },
  "19": {
    "class_type": "VAEDecode",
    "inputs": {
      "samples": [
        "18",
        0
      ],
      "vae": [
        "3",
        0
      ]
    }
  },
  "30": {
    "class_type": "SplitImageWithAlpha",
    "inputs": {
      "image": [
        "19",
        0
      ]
    }
  },
  "31": {
    "class_type": "SeedVR2LoadDiTModel",
    "inputs": {
      "model": "seedvr2_ema_3b_fp8_e4m3fn.safetensors",
      "device": "cuda:0",
      "blocks_to_swap": 0,
      "swap_io_components": false,
      "offload_device": "cpu",
      "cache_model": false,
      "attention_mode": "sdpa"
    }
  },
  "32": {
    "class_type": "SeedVR2LoadVAEModel",
    "inputs": {
      "model": "ema_vae_fp16.safetensors",
      "device": "cuda:0",
      "encode_tiled": true,
      "encode_tile_size": 1024,
      "encode_tile_overlap": 128,
      "decode_tiled": true,
      "decode_tile_size": 1024,
      "decode_tile_overlap": 128,
      "tile_debug": "false",
      "offload_device": "cpu",
      "cache_model": false
    }
  },
  "33": {
    "class_type": "SeedVR2VideoUpscaler",
    "inputs": {
      "image": [
        "30",
        0
      ],
      "dit": [
        "31",
        0
      ],
      "vae": [
        "32",
        0
      ],
      "seed": 42,
      "resolution": 2048,
      "max_resolution": 2560,
      "batch_size": 1,
      "uniform_batch_size": false,
      "color_correction": "lab",
      "temporal_overlap": 0,
      "prepend_frames": 0,
      "input_noise_scale": 0,
      "latent_noise_scale": 0,
      "offload_device": "cpu",
      "enable_debug": false
    }
  },
  "34": {
    "class_type": "ComfySwitchNode",
    "inputs": {
      "on_false": [
        "19",
        0
      ],
      "on_true": [
        "33",
        0
      ],
      "switch": [
        "24",
        0
      ]
    }
  },
  "20": {
    "class_type": "SaveImageAdvanced",
    "inputs": {
      "images": [
        "34",
        0
      ],
      "filename_prefix": "Qwen_Image_2.1_2K_Fast",
      "format": "png",
      "format.bit_depth": "8-bit",
      "format.input_color_space": "sRGB",
      "format.channels": "auto"
    }
  }
};
