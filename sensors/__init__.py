"""Sensores do dia a dia (câmbio, clima, pesquisa/notícias web, Bíblia e telemetria do sistema)."""

from sensors.bible import BiblePassage, BibleWisdomService, DailyDevotional
from sensors.finance import CurrencyQuote, FinanceSensor, MarketAssetQuote
from sensors.gesture_3d import GestureFrame, GestureTelemetryController
from sensors.gods_eye import ALL_GODS_EYE_LAYERS, GodsEyeSensor, haversine_km
from sensors.http_client import HttpResponse, ResilientHttpClient
from sensors.system_status import SystemSnapshot, SystemStatusSensor
from sensors.weather import WeatherReport, WeatherSensor
from sensors.web_research import NewsItem, ResearchResult, WebResearchSensor

__all__ = [
    "ALL_GODS_EYE_LAYERS",
    "BiblePassage",
    "BibleWisdomService",
    "CurrencyQuote",
    "DailyDevotional",
    "FinanceSensor",
    "GestureFrame",
    "GestureTelemetryController",
    "GodsEyeSensor",
    "HttpResponse",
    "MarketAssetQuote",
    "NewsItem",
    "ResearchResult",
    "ResilientHttpClient",
    "SystemSnapshot",
    "SystemStatusSensor",
    "WeatherReport",
    "WeatherSensor",
    "WebResearchSensor",
    "haversine_km",
]
