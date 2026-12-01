import streamlit as st
from supabase import create_client


@st.cache_resource
def get_supabase_client():
    """Create and cache a server-side Supabase client."""

    required_keys = ("SUPABASE_URL", "SUPABASE_SECRET_KEY")
    available_keys = list(st.secrets.keys())

    missing_keys = [
        key for key in required_keys
        if key not in st.secrets
    ]

    if missing_keys:
        available_display = (
            chr(10).join(f"- {key}" for key in available_keys)
            if available_keys else "- No root-level keys found"
        )

        raise RuntimeError(
            "Missing required Streamlit Secrets: "
            + ", ".join(missing_keys)
            + chr(10) * 2
            + "Available root-level keys:"
            + chr(10)
            + available_display
        )

    url = st.secrets["SUPABASE_URL"]
    secret_key = st.secrets["SUPABASE_SECRET_KEY"]

    if not url or not secret_key:
        raise RuntimeError(
            "SUPABASE_URL or SUPABASE_SECRET_KEY is empty."
        )

    return create_client(url, secret_key)


def test_database_connection():
    """Test access to the tickets table without exposing credentials."""
    client = get_supabase_client()
    return client.table("tickets").select("ticket_id").limit(1).execute()
