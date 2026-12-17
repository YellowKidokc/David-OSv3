"""Desktop Organizer — organize a folder with River FIS.

Pipeline: observe-only scan -> lowercase/underscore rename proposals (plus
content-informed smart names) -> .fis.json sidecars -> executive report ->
in-GUI approval -> logged, undoable apply. All FIS docs are harvested into a
SQLite FTS5 index with a search-everything page.
"""
