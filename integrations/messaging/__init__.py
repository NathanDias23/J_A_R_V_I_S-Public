"""Conectores modulares de comunicação (E-mail IMAP/SMTP, WhatsApp e Triagem Executiva)."""

from integrations.messaging.email_connector import EmailConnector, TriagedEmail
from integrations.messaging.triage import CommunicationTriageHub
from integrations.messaging.whatsapp_connector import WhatsAppConnector

__all__ = ["CommunicationTriageHub", "EmailConnector", "TriagedEmail", "WhatsAppConnector"]
