import sys
import time
import types
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parents[1] / "app"))
import engine
from crop_view import clamp, fit_aspect
from engine import SIZES, Engine, Settings, orient, render


class Picture(unittest.TestCase):
    def test_every_mode_has_exact_output_size(self):
        for shape in ((1080, 1920, 3), (1920, 1080, 3), (480, 640, 3), (37, 1001, 3)):
            img = np.random.randint(0, 255, shape, np.uint8)
            for size, (w, h) in SIZES.items():
                for fit in ("fill", "bars", "blur"):
                    for rect in ((0, 0, 1, 1), (.92, .92, .08, .08), (.3, .1, .2, .7)):
                        out = render(img, Settings(crop=rect, fit=fit, size=size))
                        self.assertEqual(out.shape, (h, w, 3))
                        self.assertEqual(out.dtype, np.uint8)

    def test_crop_selects_area(self):
        img = np.zeros((720, 1280, 3), np.uint8)
        img[:, 640:] = (255, 0, 0)
        out = render(img, Settings(crop=(.5, 0, .5, 1)))
        self.assertTrue((out[..., 0] > 250).all() and (out[..., 1] < 5).all())

    def test_orient(self):
        img = np.zeros((10, 20, 3), np.uint8)
        img[0, 0] = 255
        self.assertEqual(orient(img, Settings(rotation=90)).shape, (20, 10, 3))
        self.assertEqual(orient(img, Settings(rotation=90))[0, 9, 0], 255)
        self.assertEqual(orient(img, Settings(mirror=True))[0, 19, 0], 255)

    def test_looks(self):
        img = np.full((720, 1280, 3), (200, 100, 50), np.uint8)
        bw = render(img, Settings(look="bw"))[0, 0]
        self.assertEqual(len(set(bw.tolist())), 1)
        warm = render(img, Settings(look="warm"))[0, 0]
        self.assertGreater(warm[0], 200)
        self.assertLess(warm[2], 50)
        self.assertGreater(render(img, Settings(brightness=40))[0, 0, 1], 130)

    def test_speed_1080p(self):
        img = np.random.randint(0, 255, (1080, 1920, 3), np.uint8)
        s = Settings(fit="blur", look="vivid", brightness=10, size="1080p", crop=(.1, 0, .5, 1))
        start = time.perf_counter()
        for _ in range(20):
            render(img, s)
        ms = (time.perf_counter() - start) * 50
        print(f"1080p, teuerster Modus: {ms:.1f} ms je Bild")
        self.assertLess(ms, 33)


class CropMath(unittest.TestCase):
    def test_aspect_inside_image(self):
        for ratio in (.2, .56, 1, 1.8, 4):
            x, y, w, h = fit_aspect((0, 0, 1, 1), ratio)
            self.assertAlmostEqual(w / h, ratio)
            self.assertTrue(x >= 0 and y >= 0 and x + w <= 1.0001 and y + h <= 1.0001)

    def test_clamp(self):
        self.assertEqual(clamp((.9, -1, .5, .5)), (.5, 0, .5, .5))


class VirtualCamera(unittest.TestCase):
    def test_frames_reach_camera_and_size_change_reopens(self):
        sent, opened = [], []

        class Camera:
            device = "Test"
            def __init__(self, w, h, fps, **kw): self.size = (w, h); opened.append(self.size)
            def send(self, f): assert f.shape == (self.size[1], self.size[0], 3); sent.append(f)
            def close(self): pass

        old = sys.modules.get("pyvirtualcam")
        sys.modules["pyvirtualcam"] = types.SimpleNamespace(Camera=Camera)
        try:
            e = Engine(lambda *a: None, lambda *a: None)
            e.camera_wanted = True
            e.push(np.full((720, 1280, 3), 77, np.uint8))
            e.start()
            time.sleep(.5)
            e.update(size="1080p")
            time.sleep(.5)
            e.stop()
        finally:
            sys.modules.pop("pyvirtualcam")
            if old:
                sys.modules["pyvirtualcam"] = old
        self.assertEqual(opened, [(1280, 720), (1920, 1080)])
        self.assertTrue(any((f == 77).all() for f in sent))
        self.assertGreater(len(sent), 20)


if __name__ == "__main__":
    unittest.main()
