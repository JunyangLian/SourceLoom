# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_data_files
from PyInstaller.utils.hooks import collect_dynamic_libs
from PyInstaller.utils.hooks import collect_submodules
from PyInstaller.utils.hooks import collect_all

datas = []
binaries = []
hiddenimports = [
    'shiyuan.api', 'shiyuan.mcp_server', 'shiyuan.smart_intent',
    'shiyuan.smart_search', 'shiyuan.smart_model', 'jieba',
    'rapidocr.inference_engine.onnxruntime', 'rapidocr.inference_engine.onnxruntime.main',
    'rapidocr.inference_engine.onnxruntime.provider_config',
]
hiddenimports += collect_submodules('shiyuan.personal_agent')
# jieba 只保留基础分词与词性标注；lac_small 与 analyse 未被产品代码使用。
datas += collect_data_files('jieba', excludes=['lac_small', 'analyse'])
datas += collect_data_files('rapidocr')
datas += collect_data_files('onnxruntime')
binaries += collect_dynamic_libs('onnxruntime')
hiddenimports += collect_submodules('uvicorn')
hiddenimports += ['pg0']
datas += collect_data_files('pg0', includes=['bin/*', 'py.typed'])
tmp_ret = collect_all('pypdfium2')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
# 本地翻译：ctranslate2（约 65 MiB）与 sentencepiece 不再随基础安装包分发；
# 运行时由 translation.engine_status() 检测缺失并提示改用已配置的生成模型。


a = Analysis(
    ['sidecar.py'],
    pathex=['.'],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        'onnx', 'torch', 'paddle', 'openvino', 'tensorrt', 'jupyter_client',
        'ipykernel', 'zmq', 'PyQt5', 'matplotlib', 'pandas', 'tkinter',
        # 这些是开发/评测环境里的可选依赖：打包版只用 ONNX Runtime，
        # 不带上 transformers/torch 及其拉进来的数据集与科学计算栈（会让产物膨胀 20 倍）。
        'transformers', 'tokenizers', 'sentence_transformers', 'datasets',
        'torchvision', 'torchaudio', 'bitsandbytes', 'sklearn', 'scipy',
        'statsmodels', 'geopandas', 'pyproj', 'fiona', 'pyogrio', 'netCDF4',
        'xarray', 'dask', 'numba', 'llvmlite', 'pyarrow', 'sqlalchemy',
        'pytest', 'IPython', 'jedi', 'nbformat', 'altair', 'boto3', 'botocore',
        'zarr', 'cv2.gapi', 'tensorflow', 'winsdk',
        # 本地翻译引擎改为可选；huggingface_hub / hf_xet 仅被 ctranslate2 的转换器间接引用。
        'ctranslate2', 'sentencepiece', 'huggingface_hub', 'hf_xet',
        # 编译期工具与 jieba 未使用的扩展。
        'Cython', 'cython', 'jieba.analyse', 'jieba.lac_small',
        # pywin32 的 MFC 图形组件（win32ui / pywin）只在交互式 makepy 中使用。
        'pywin', 'win32ui', 'Pythonwin',
        # 以下为产品未使用的可选/传递依赖，去掉不影响功能与质量：
        # AVIF 不在支持的图片格式内；readline/pythonnet 只服务交互式 IronPython 分支；
        # win32com 仅被 appdirs 的可选路径引用；dns/httpx/zstandard/email_validator 仅服务可选邮箱校验；
        # bcrypt 仅被 cryptography 的 SSH 序列化模块引用。
        'PIL._avif', 'PIL.AvifImagePlugin',
        'pyreadline3', 'readline', 'rlcompleter', 'clr', 'clr_loader', 'pythonnet',
        'win32com', 'win32', 'pythoncom', 'pywintypes',
        'zstandard', 'dns', 'httpx', 'httpcore', 'email_validator',
        'bcrypt',
    ],
    noarchive=False,
    optimize=0,
)


def _drop_entries(entries, markers):
    return [
        entry for entry in entries
        if not any(marker in str(entry[0]).replace("\\", "/").lower() for marker in markers)
    ]


# OCR 只使用 OpenCV 的图片接口；去掉视频编解码插件，避免把 ffmpeg DLL 打进安装包。
# 同时兜底剔除已被 excludes 排除但仍可能作为数据/二进制被带上的文件。
a.binaries = _drop_entries(a.binaries, (
    "opencv_videoio_", "pythonwin/", "ctranslate2/", "sentencepiece/", "hf_xet/", "cython/",
    "pil/_avif", "pythonnet/", "clr_loader/", "win32com/", "win32/", "pywin32_system32/",
    "zstandard/", "bcrypt/",
))
a.datas = _drop_entries(a.datas, (
    "jieba/analyse/", "jieba/lac_small/", "ctranslate2/", "sentencepiece/", "hf_xet/", "cython/",
))
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='shiyuan-core',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name='shiyuan-core',
)
