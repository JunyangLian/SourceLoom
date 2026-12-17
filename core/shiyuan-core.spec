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
datas += collect_data_files('jieba')
datas += collect_data_files('rapidocr')
datas += collect_data_files('onnxruntime')
binaries += collect_dynamic_libs('onnxruntime')
hiddenimports += collect_submodules('uvicorn')
hiddenimports += collect_submodules('winsdk')
hiddenimports += ['pg0']
datas += collect_data_files('pg0', includes=['bin/*', 'py.typed'])
tmp_ret = collect_all('pypdfium2')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
# 本地翻译：ctranslate2 自带 CPU 动态库，随 onedir 一起分发。
# 构建机未安装时跳过，运行时会给出「缺少本地翻译组件」的提示。
try:
    binaries += collect_dynamic_libs('ctranslate2')
    hiddenimports += collect_submodules('ctranslate2')
    hiddenimports += ['sentencepiece']
except Exception:
    pass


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
        'zarr', 'cv2.gapi', 'tensorflow',
    ],
    noarchive=False,
    optimize=0,
)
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
