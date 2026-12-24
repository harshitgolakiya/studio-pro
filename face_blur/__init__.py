"""Clinic Face Blur core (Studio Tools > Face blur; UI lives in face_blur_ui.py).

Offline feature that batch-detects faces in event photos, lets an operator
classify every face as Child / Adult, and exports copies with child faces
strongly blurred. Nothing ever leaves the machine: detection is OpenCV YuNet
running locally and no identity recognition or age estimation is performed.
"""

__version__ = "1.0.0"
APP_NAME = "Clinic Face Blur"
