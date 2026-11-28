#!/usr/bin/env python3
"""Rule-based category assignment for AgentTrust servers.

Exactly ONE category per server, scored from the server's own words
(name + title + description). Distinct keyword hits in name/title weigh
x2, description hits x1. Highest score wins; ties go to the earliest
category in CATEGORIES (the list is in priority order, most specific
first). Zero hits -> "Other".

Matching uses a start-of-word boundary, so "price" also matches
"prices", "sdk" matches "SDKs", "database" matches "databases" —
while "gpt" does NOT match inside "chatgpt". A few short, ambiguous
keywords are matched as whole words only (FULL_WORD): "sec" must not
hit "section", "ban" must not hit "bank", "chat" must not hit
"chatgpt". Keyword lists carry singular stems only, so one concept
never counts twice.
"""
import re

CATEGORIES = [
    ("Developer Tools", [
        "documentation", "docs", "developer", "coding", "code",
        "git", "github", "gitlab", "api", "sdk", "debug", "bug",
        "terminal", "compiler", "programming", "software", "deploy",
        "repository", "repo", "devops", "docker", "kubernetes",
        "dns", "domain", "wordpress", "ui",
    ]),
    ("AI & Models", [
        "ai model", "ai agent", "ai tools", "ai-powered", "ai automation",
        "ai visibility", "artificial intelligence", "machine learning",
        "deep learning", "llm", "large language model", "inference", "gpt",
        "chatbot", "embeddings", "stable diffusion", "text to image",
        "image generation", "generate images", "generate image", "generate",
        "text to speech", "text-to-speech", "speech to text", "generative",
        "neural",
    ]),
    ("Search & Web", [
        "search", "serp", "seo", "aeo", "crawl", "scrape", "scraping",
        "scraper", "search engine", "browser", "browsing", "news",
        "headlines", "wikipedia", "trends", "keyword", "google search",
        "answer engine",
    ]),
    ("Data & Databases", [
        "database", "sql", "postgres", "mysql", "mongo", "redis", "sqlite",
        "spreadsheet", "csv", "excel", "dataset", "analytics", "bigquery",
        "snowflake", "elasticsearch", "statistics",
    ]),
    ("Finance & Payments", [
        "finance", "financial", "bank", "payment", "invoice", "billing",
        "crypto", "bitcoin", "ethereum", "blockchain", "wallet", "trading",
        "trades", "stock", "shares", "money", "accounting", "tax", "vat",
        "payroll", "expense", "fund", "investing", "investment", "investor",
        "portfolio", "sec", "filing", "edgar", "polymarket",
        "prediction market",
    ]),
    ("Shopping & Prices", [
        "price", "costs", "shop", "store", "product", "deal", "discount",
        "ecommerce", "e-commerce", "coupon", "amazon", "ebay", "shopify",
        "walmart", "grocery", "cart", "checkout", "real estate", "property",
        "for sale",
    ]),
    ("Games", [
        "game", "gaming", "steam", "player", "ban", "minecraft", "roblox",
        "chess", "gta", "video game", "esport", "xbox", "playstation",
        "nintendo",
    ]),
    ("Files & Storage", [
        "file", "storage", "upload", "download", "drive", "dropbox",
        "backup", "pdf", "cloud storage",
    ]),
    ("Design & Media", [
        "design", "image", "video", "audio", "music", "photo", "figma",
        "canva", "illustration", "logo", "media", "youtube", "spotify",
        "podcast", "sound", "creative", "ad creative", "video ad",
        "narration",
    ]),
    ("Productivity", [
        "productivity", "calendar", "task", "todo", "to-do", "note",
        "notion", "project management", "meeting", "schedule", "reminder",
        "workflow", "automation", "marketing", "advertising", "campaign",
        "ads", "lead", "crm", "sales", "hiring", "hire", "job", "startup",
        "founders", "time off",
    ]),
    ("Communication", [
        "chat", "message", "messaging", "communication", "email", "mail",
        "sms", "whatsapp", "telegram", "discord", "slack", "social",
        "twitter", "instagram", "linkedin", "facebook", "threads",
        "bluesky", "tweet", "newsletter", "substack", "reddit", "contact",
        "phone", "outreach", "publish",
    ]),
    ("Travel & Maps", [
        "travel", "hotel", "flight", "aviation", "airshow", "airport",
        "trip", "tour", "booking", "map", "place", "location", "weather",
        "forecast", "address", "restaurant", "beach",
    ]),
]

CATEGORY_LABELS = [label for label, _ in CATEGORIES] + ["Other"]

FULL_WORD = {"sec", "ban", "chat"}


def _pattern(kw):
    if kw in FULL_WORD:
        return re.compile(r"\b" + re.escape(kw) + r"\b")
    return re.compile(r"\b" + re.escape(kw))


_PATTERNS = {
    label: [_pattern(kw) for kw in kws]
    for label, kws in CATEGORIES
}


def _hits(text, label):
    return sum(1 for pat in _PATTERNS[label] if pat.search(text))


def categorize(name, title, description):
    head = f"{name or ''} {title or ''}".lower()
    body = (description or "").lower()
    best, best_score = "Other", 0
    for label, _ in CATEGORIES:
        score = 2 * _hits(head, label) + _hits(body, label)
        if score > best_score:
            best, best_score = label, score
    return best
