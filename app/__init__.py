import logging

from flask import Flask, jsonify
from flask_cors import CORS

from .config import Config
from .extensions import db, migrate


def create_app(config_class=Config):
    app = Flask(__name__)
    app.config.from_object(config_class)
    app.logger.setLevel(logging.INFO)

    db.init_app(app)
    migrate.init_app(app, db)
    CORS(
        app,
        origins=[app.config["FRONTEND_ORIGIN"]],
        allow_headers=["Content-Type", "Authorization"],
    )

    from . import models  # noqa: F401 — register models with SQLAlchemy

    from .routes import admin, auth, bookings, public, webhooks

    app.register_blueprint(auth.bp)
    app.register_blueprint(public.bp)
    app.register_blueprint(bookings.bp)
    app.register_blueprint(admin.bp)
    app.register_blueprint(webhooks.bp)

    @app.get("/api/health")
    def health():
        return jsonify({"status": "ok"})

    @app.errorhandler(404)
    def not_found(e):
        return jsonify({"error": "Not found"}), 404

    @app.errorhandler(500)
    def server_error(e):
        return jsonify({"error": "Something went wrong on our side."}), 500

    return app
