"""Explicit schema range understood by committed snapshot proof readers.

Do not derive the ceiling from the migration registry: a future migration must
receive compatibility review before archives or coherence proof admit it.
The committed authority marker remains version 18 independently of this range.
"""

COMMITTED_SCHEMA_MIN = 15
COMMITTED_SCHEMA_MAX = 39
