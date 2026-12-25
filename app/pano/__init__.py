"""AeroPano 720 panorama stitching engine.

Pipeline: metadata -> pose alignment -> exposure -> spherical warp -> blending -> GPano output.
Inspired by the open-source projects DJIPanoBuilder and PanoStitchPy (both MIT).
"""

__version__ = "1.0.0"
