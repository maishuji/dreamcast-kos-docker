"""Build defaults and source locations shared by the legacy entry points."""

DEFAULT_DC_CHAIN_PROFILE = "16.2.0"
KOS_REPOSITORY = "https://github.com/KallistiOS/KallistiOS.git"
KOS_TAGS_URL = "https://api.github.com/repos/maishuji/KallistiOS/tags"
KOS_PORTS_TAGS_URL = "https://api.github.com/repos/maishuji/kos-ports/tags"
# Release tags (vX.Y.Z) of the original repositories (PRD R1). GLdc has none in use.
KOS_RELEASES_URL = "https://api.github.com/repos/KallistiOS/KallistiOS/tags"
KOS_PORTS_RELEASES_URL = "https://api.github.com/repos/KallistiOS/kos-ports/tags"
KOS_PROFILES_URL = (
    "https://api.github.com/repos/KallistiOS/KallistiOS/contents/"
    "utils/kos-chain/profiles/dreamcast"
)
GLDC_BRANCHES_URL = (
    "https://gitlab.com/api/v4/projects/quentin.cartier.dev%2FGLdc/repository/branches"
)
# Sources of the KOS image (ADR-0006). `master` and vX.Y.Z releases come from the
# original repositories; dated snapshots and every other ref from the forks.
# assets/kos-ready/source_build.py repeats this table inside the image.
ORIGINS = ("original", "fork")
ORIGIN_CHOICES = ("auto", *ORIGINS)
REPOSITORIES = {
    "kos": {"original": "https://github.com/KallistiOS/KallistiOS.git",
            "fork": "https://github.com/maishuji/KallistiOS.git"},
    "kos_ports": {"original": "https://github.com/KallistiOS/kos-ports.git",
                  "fork": "https://github.com/maishuji/kos-ports"},
    "gldc": {"original": "https://gitlab.com/simulant/GLdc.git",
             "fork": "https://gitlab.com/quentin.cartier.dev/GLdc.git"},
}
REQUEST_TIMEOUT = 30
# The compatibility check only warns, so it must not hold a build up for long.
COMPATIBILITY_TIMEOUT = 10
REF_PAGE_SIZE = 100
MAX_REF_PAGES = 20
CATALOG_CACHE_TTL = 60 * 60
CATALOG_CACHE_VERSION = 1
TOOLCHAIN_PROFILES = "utils/kos-chain/profiles/dreamcast"
TOOLCHAIN_DOCKERFILE = "utils/kos-chain/docker/Dockerfile"
READY_CONTEXT_FILES = ("Dockerfile", "apk-retry.sh", "source_build.py")
