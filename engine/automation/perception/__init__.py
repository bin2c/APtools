"""Read-only perception layer.

Invariant: nothing in this package may import input backends or call any
keyboard/mouse input function.  Consumers receive frames from CaptureHub.
"""
