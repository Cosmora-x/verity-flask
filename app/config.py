import os

from dotenv import load_dotenv

load_dotenv()


class Config:
    SECRET_KEY = os.environ.get("SECRET_KEY", "dev-change-me")
    JWT_SECRET = os.environ.get("JWT_SECRET", "dev-jwt-change-me")
    JWT_EXPIRY_DAYS = int(os.environ.get("JWT_EXPIRY_DAYS", "7"))

    SQLALCHEMY_DATABASE_URI = os.environ.get(
        "DATABASE_URL", "postgresql+psycopg://verity:verity@localhost:55432/verity"
    )
    SQLALCHEMY_TRACK_MODIFICATIONS = False

    FRONTEND_ORIGIN = os.environ.get("FRONTEND_ORIGIN", "http://localhost:5173")

    PAYMENTS_MODE = os.environ.get("PAYMENTS_MODE", "stub")  # stub | live
    STRIPE_SECRET_KEY = os.environ.get("STRIPE_SECRET_KEY", "")
    STRIPE_WEBHOOK_SECRET = os.environ.get("STRIPE_WEBHOOK_SECRET", "")

    EMAIL_MODE = os.environ.get("EMAIL_MODE", "console")  # console | sendgrid
    SENDGRID_API_KEY = os.environ.get("SENDGRID_API_KEY", "")

    HOLD_MINUTES = int(os.environ.get("HOLD_MINUTES", "20"))

    # Bookable window within a day, venue-local time
    DAY_OPEN_HOUR = 8
    DAY_CLOSE_HOUR = 23

    SELF_CANCEL_MIN_HOURS = 48
