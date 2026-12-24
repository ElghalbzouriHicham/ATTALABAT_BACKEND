"""Extrait la signature d'un papier scanné (PDF ou image) : PNG à fond transparent.

Si SIGNATURE_MODEL_PATH pointe vers un modèle YOLO, la signature y est détectée ; sinon (ou si rien
n'est détecté) on suppose que la feuille ne contient que la signature.
"""
from functools import lru_cache

import cv2
import numpy as np

from . import config

DPI = 200
MAX_WIDTH = 600
PADDING = 0.08
MIN_CONF = 0.25
MAX_PIXELS = 40_000_000
MAX_PAGES = 3


def charger_pages(contenu: bytes) -> list:
    if contenu[:5] == b"%PDF-":
        import fitz  # PyMuPDF
        pages = []
        with fitz.open(stream=contenu, filetype="pdf") as doc:
            for p in list(doc)[:MAX_PAGES]:
                pix = p.get_pixmap(dpi=DPI)
                img = np.frombuffer(pix.samples, np.uint8).reshape(pix.h, pix.w, pix.n)
                pages.append(cv2.cvtColor(img, cv2.COLOR_RGB2BGR if pix.n == 3 else cv2.COLOR_RGBA2BGR))
        if not pages:
            raise ValueError("PDF vide")
        return pages
    img = cv2.imdecode(np.frombuffer(contenu, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError("Fichier illisible : envoyez un PDF, un JPG ou un PNG")
    if img.shape[0] * img.shape[1] > MAX_PIXELS:
        raise ValueError("Image trop grande")
    return [img]


@lru_cache(maxsize=1)
def _modele(chemin: str):
    from ultralytics import YOLO  # chargé une seule fois : le chargement est lent
    return YOLO(chemin)


def detecter_yolo(pages):
    chemin = config.env("SIGNATURE_MODEL_PATH")
    if not chemin:
        return None
    modele, meilleur = _modele(chemin), None
    for i, img in enumerate(pages):
        for b in modele.predict(img, conf=MIN_CONF, verbose=False)[0].boxes:
            x1, y1, x2, y2 = map(int, b.xyxy[0].tolist())
            cand = (i, x1, y1, x2 - x1, y2 - y1, float(b.conf[0]))
            if meilleur is None or cand[5] > meilleur[5]:
                meilleur = cand
    return meilleur


def en_transparent(crop):
    """Fond -> transparent, encre conservée, recadré sur la signature (BGRA)."""
    gris = cv2.GaussianBlur(cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY), (3, 3), 0)
    fond = cv2.medianBlur(cv2.dilate(gris, np.ones((7, 7), np.uint8)), 21)
    diff = cv2.subtract(fond, gris)
    t, _ = cv2.threshold(diff, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    alpha = np.clip((diff.astype(np.float32) - t * 0.4) * (255 / (t * 0.8 + 1)), 0, 255).astype(np.uint8)

    n, labels, stats, _ = cv2.connectedComponentsWithStats((alpha > 40).astype(np.uint8))
    garde = np.zeros_like(alpha)
    for k in range(1, n):
        if stats[k, cv2.CC_STAT_AREA] >= 20:  # supprime les poussières
            garde[labels == k] = 255
    alpha = cv2.bitwise_and(alpha, garde)

    ys, xs = np.where(alpha > 20)
    if len(xs) < 50:
        raise ValueError("Aucune encre trouvée : signature introuvable")
    sortie = cv2.cvtColor(crop, cv2.COLOR_BGR2BGRA)
    sortie[:, :, 3] = alpha
    sortie = sortie[max(ys.min() - 4, 0): ys.max() + 5, max(xs.min() - 4, 0): xs.max() + 5]
    if sortie.shape[1] > MAX_WIDTH:
        f = MAX_WIDTH / sortie.shape[1]
        sortie = cv2.resize(sortie, None, fx=f, fy=f, interpolation=cv2.INTER_AREA)
    return sortie


def extraire(contenu: bytes) -> tuple[bytes, str]:
    """Retourne (PNG, méthode utilisée). Lève ValueError avec un message lisible."""
    pages = charger_pages(contenu)
    det = detecter_yolo(pages)
    if det:
        pg, x, y, w, h, conf = det
        methode = f"détection automatique ({conf:.0%})"
    else:
        pg, x, y, w, h = 0, 0, 0, pages[0].shape[1], pages[0].shape[0]
        methode = "page entière"
    img = pages[pg]
    H, W = img.shape[:2]
    px, py = int(w * PADDING), int(h * PADDING)
    crop = img[max(y - py, 0): min(y + h + py, H), max(x - px, 0): min(x + w + px, W)]
    png = cv2.imencode(".png", en_transparent(crop))[1].tobytes()
    return png, methode