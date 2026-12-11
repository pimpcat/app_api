import os

# Perfiles de watcher solo en JSON: pytest nunca escribe atlas_admin.watcher_profile.
os.environ["INEGI_WATCHER_PROFILE_STORE"] = "file"
