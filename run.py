import os
from player_wiki.runtime_app import create_runtime_app, close_runtime_app
from player_wiki.prepared_character_supervisor import attach_prepared_worker


app = create_runtime_app(start_prepared_worker=False)


if __name__ == "__main__":
    try:
        profile_output = os.environ.get("PLAYER_WIKI_LOCAL_PROFILE_DIR", "").strip()
        if profile_output:
            from pathlib import Path
            from werkzeug.middleware.profiler import ProfilerMiddleware

            if not app.config.get("LIVE_DIAGNOSTICS", False):
                raise ValueError("Local request profiling requires live diagnostics.")
            profile_directory = Path(profile_output)
            if not profile_directory.is_absolute():
                raise ValueError("Local request profiling requires an absolute directory.")
            profile_directory = profile_directory.resolve(strict=True)
            source_root = Path(__file__).resolve().parent
            if (not profile_directory.is_dir() or profile_directory == source_root
                    or source_root in profile_directory.parents):
                raise ValueError("Local request profiles require an existing directory outside source.")
            app.wsgi_app = ProfilerMiddleware(
                app.wsgi_app, stream=None, profile_dir=str(profile_directory),
                filename_format="request.{time:.6f}.prof",
            )
        # The reloader parent does not serve traffic or own a worker child.
        if not app.config["DEBUG"] or os.environ.get("WERKZEUG_RUN_MAIN") == "true":
            attach_prepared_worker(app)
        app.run(
            host=app.config["HOST"],
            port=app.config["PORT"],
            debug=app.config["DEBUG"],
        )
    finally:
        close_runtime_app(app)
