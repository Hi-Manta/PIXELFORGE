"""PIXELFORGE engine: classical (non-AI) image analysis and enhancement."""
import platform


def versions():
    import cv2
    import django
    import numpy
    import PIL

    return {
        "Python": platform.python_version(),
        "Django": django.get_version(),
        "OpenCV": cv2.__version__,
        "Pillow": PIL.__version__,
        "NumPy": numpy.__version__,
    }
