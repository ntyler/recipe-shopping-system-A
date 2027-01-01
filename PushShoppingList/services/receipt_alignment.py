"""Conservative geometry for vertical receipt scans. All coordinates are preview pixels."""
import math

import cv2
import numpy as np


def _corners(image, transform):
    h, w = image.shape
    return np.array([[0, 0, 1], [w, 0, 1], [0, h, 1], [w, h, 1]]) @ transform[:2].T


def deskew(image):
    """Use multiple consistent text baselines. Leave tiny or ambiguous scans untouched."""
    h, w = image.shape
    if min(w, h) < 120:
        return np.eye(3)
    ink = cv2.adaptiveThreshold(image, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                                cv2.THRESH_BINARY_INV, 31, 12)
    rows = cv2.dilate(ink, np.ones((2, max(7, w // 40)), np.uint8))
    contours, _ = cv2.findContours(rows, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    angles = []
    for contour in contours:
        _, (a, b), angle = cv2.minAreaRect(contour)
        if b > a:
            a, b, angle = b, a, angle + (90 if angle < 0 else -90)
        if a > w * .14 and 3 < b < a / 3 and abs(angle) < 12:
            angles.append(angle)
    if len(angles) < 4:
        return np.eye(3)
    tilt = float(np.median(angles))
    if abs(tilt) < .25 or np.median(np.abs(np.asarray(angles) - tilt)) > 1.6:
        return np.eye(3)
    return np.vstack((cv2.getRotationMatrix2D((w / 2, h / 2), tilt, 1), [0, 0, 1]))


def _matches(a, b):
    # Reject lookalike characters and many-to-one matches, common on register tape.
    pairs = cv2.BFMatcher().knnMatch(a, b, k=2)
    return {(x.queryIdx, x.trainIdx) for x, y in pairs if x.distance < .74 * y.distance}


def _align(above, below):
    """Accept only broadly supported transforms from the next top to the earlier bottom."""
    h, w = above.shape
    height, width = below.shape
    if min(w, h, width, height) < 120:
        return None
    detector = cv2.SIFT_create(nfeatures=2200)
    offset = h // 6
    top, a = detector.detectAndCompute(above[offset:], None)
    bottom, b = detector.detectAndCompute(below[:height * 5 // 6], None)
    if min(len(top), len(bottom)) < 12:
        return None
    inverse = _matches(b, a)
    pairs = sorted((x, y) for x, y in _matches(a, b) if (y, x) in inverse)
    if len(pairs) < 12:
        return None
    src = np.float32([bottom[j].pt for _, j in pairs])
    dst = np.float32([top[i].pt for i, _ in pairs]) + (0, offset)
    matrix, mask = cv2.estimateAffinePartial2D(src, dst, ransacReprojThreshold=2.6)
    # Repeated digits produce many distractors. Allow a smaller inlier ratio
    # for a large consensus, then check the entire overlap at pixel level.
    if matrix is None or mask.sum() < max(12, len(pairs) * (.25 if mask.sum() >= 40 else .48)):
        return None
    hits = dst[mask.ravel() > 0]
    scale = math.hypot(*matrix[:, 0])
    if (not .56 <= scale <= 1.8 or abs(math.atan2(matrix[1, 0], matrix[0, 0])) > .25
            or np.ptp(hits[:, 0]) < w * .28 or np.ptp(hits[:, 1]) < 24):
        return None
    return np.vstack((matrix, [0, 0, 1]))


def _seam(a, b, first, second):
    """Find a clear horizontal gap inside visually matching, fully covered rows."""
    p, q = _corners(a, first), _corners(b, second)
    start, end = math.ceil(max(q[:2, 1])), math.floor(min(p[2:, 1]))
    left, right = math.ceil(max(min(p[:, 0]), min(q[:, 0]))), math.floor(min(max(p[:, 0]), max(q[:, 0])))
    w, h = right-left, end-start
    if (h < 48 or w < 100 or w * h > 4_000_000 or start - max(p[:2, 1]) < 24
            or min(q[2:, 1]) - end < 24 or w < .82 * max(np.ptp(p[:, 0]), np.ptp(q[:, 0]))):
        return None

    # Check the full width, including text that appears in just one side margin.
    left = math.floor(min(min(p[:, 0]), min(q[:, 0])))
    w = math.ceil(max(max(p[:, 0]), max(q[:, 0]))) - left

    def edges(img, transform):
        mat = transform[:2].copy()
        mat[:, 2] -= (left, start)
        patch = cv2.warpAffine(img, mat, (w, h), borderMode=cv2.BORDER_REPLICATE)
        return cv2.Canny(cv2.GaussianBlur(patch, (3, 3), 0), 45, 105)

    x, y = edges(a, first), edges(b, second)
    # A repeated logo, one common price column or an unrelated middle row is unsafe.
    kernel = np.ones((5, 5), np.uint8)
    for src, other in ((x, y), (y, x)):
        if np.count_nonzero(src) < 200:
            return None
        missed = (src > 0) & (cv2.dilate(other, kernel) == 0)
        if missed.sum() > np.count_nonzero(src) * .105:
            return None
        if any(strip.sum() > max(25, np.count_nonzero(ref) * .28)
               for strip, ref in zip(np.array_split(missed, 6), np.array_split(src, 6))):
            return None
    ink = np.count_nonzero(x | y, axis=1)
    density = np.convolve(ink, np.ones(5), mode="same")
    gap = min(range(h // 4, h * 3 // 4), key=lambda i: (density[i], abs(i - h / 2)))
    return start + gap if density[gap] <= max(5, w * .013) else None


def layout(images):
    """Return one page of clipped sections, or full uncut pages if even one join is uncertain."""
    rotations = [deskew(image) for image in images]
    transforms, cuts = rotations[:1], []
    for a, b in zip(images, images[1:]):
        relative = _align(a, b)
        if relative is None:
            break
        transform = transforms[-1] @ relative
        if not .45 <= np.linalg.norm(transform[:2, 0]) <= 2.2:
            break
        cut = _seam(a, b, transforms[-1], transform)
        if cut is None or (cuts and cut <= cuts[-1] + 20):
            break
        cuts.append(cut)
        transforms.append(transform)
    if len(transforms) != len(images):
        return [[(i, rotation, None, None)] for i, rotation in enumerate(rotations)]
    return [[(i, matrix, low, high) for i, (matrix, low, high) in enumerate(
        zip(transforms, [None] + cuts, cuts + [None]))]]
