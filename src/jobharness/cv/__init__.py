"""CV tailoring: claim inventory, tailoring spec, fabrication check, renderer, compiler.

The model never writes LaTeX. It sends a TailorSpec whose every line cites claim IDs
from the inventory; code checks the spec and renders the .tex from the master.
"""
