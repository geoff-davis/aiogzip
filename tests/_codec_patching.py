"""Test helpers for codec objects, which use ``__slots__``.

Slotted instances have no ``__dict__``, so a test can neither assign a
replacement method on one instance nor snapshot its state with ``vars()``.
"""

from types import MemberDescriptorType
from typing import Any, Callable, Dict

import pytest


def patch_codec_method(
    monkeypatch: pytest.MonkeyPatch,
    codec: object,
    name: str,
    replacement: Callable[..., Any],
) -> None:
    """Make ``codec.<name>`` call ``replacement`` for this instance only.

    ``replacement`` is called like an instance attribute would be, without
    ``self``. Other instances of the class keep the original method, and
    ``monkeypatch`` restores the class afterwards. Fetch the original bound
    method before calling this if the replacement delegates to it.
    """
    cls = type(codec)
    original = getattr(cls, name)

    def dispatch(self: object, *args: Any, **kwargs: Any) -> Any:
        if self is codec:
            return replacement(*args, **kwargs)
        return original(self, *args, **kwargs)

    monkeypatch.setattr(cls, name, dispatch)


def codec_state(codec: object) -> Dict[str, Any]:
    """Return every assigned slot of a codec, keyed by its attribute name."""
    # Read the slot descriptors themselves: their names are already mangled,
    # and this covers every valid __slots__ spelling.
    state: Dict[str, Any] = {}
    for cls in type(codec).__mro__:
        for name, member in vars(cls).items():
            if not isinstance(member, MemberDescriptorType):
                continue
            # Read through the descriptor so a class attribute or
            # __getattr__ cannot mask or invent a slot value.
            try:
                state[name] = member.__get__(codec, type(codec))
            except AttributeError:
                continue
    return state
