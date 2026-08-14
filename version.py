"""Single source of truth for the app version.

Normally you don't edit this by hand: run the "Build desktop app" workflow
from the Actions tab with a version typed into the input box, and it bumps
__version__ here, commits, tags, builds, and publishes a GitHub Release --
see .github/workflows/build.yml (the `prepare` job does the bump/commit/tag).

__build__ is the short commit SHA the app was built from. The workflow
overwrites it for every build (release or manual/dev), so the Settings
window always shows exactly which commit a given .exe/.app came from --
not just which version was last bumped in source.
"""

__version__ = "1.0.2"
__build__ = "dev"
