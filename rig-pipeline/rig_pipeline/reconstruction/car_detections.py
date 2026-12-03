"""Vehicle classes and polygon extraction for the shared COCO detector."""

import cv2

VEHICLE_CLASSES = {3: "car", 4: "motorcycle", 6: "bus", 8: "truck"}


def mask_polygon(mask):
    contours, _ = cv2.findContours(
        mask.astype("uint8"), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
    )
    if not contours:
        return None
    contour = max(contours, key=cv2.contourArea)
    if cv2.contourArea(contour) < 24:
        return None
    return cv2.approxPolyDP(contour, 0.8, True).reshape(-1, 2).tolist()
