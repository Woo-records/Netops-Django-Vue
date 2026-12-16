"""Report configuration and local dependencies separately from unverified external services."""
import importlib.util
from pathlib import Path
import shutil


def capability_status(config):
    collect = config.COLLECT_CONFIG
    script = Path(str(collect.get('script') or ''))
    interpreter = Path(str(collect.get('python') or ''))
    controller_source = config.SOURCE_CONFIG.get('mode') == 'controller_readonly'
    controller_ready = bool(config.SOURCE_CONFIG.get('source_host') and
                            config.ARUBA_CONFIG.get('username') and config.ARUBA_CONFIG.get('password'))
    pdf_ready = False
    try:
        from weasyprint import HTML
        pdf_ready = HTML is not None
    except Exception:
        pass
    return {
        'pdf_required': True, 'pdf_ready': pdf_ready,
        'ping_binary_present': bool(shutil.which('ping')),
        'icmp_permission': 'not_verified',
        'ttl_enabled': bool(config.RUN_MODE.get('enable_ttl_detect')),
        'port_scan_enabled': bool(config.RUN_MODE.get('enable_port_scan')),
        'collector_enabled': controller_source or bool(collect.get('enabled')),
        'source_mode': config.SOURCE_CONFIG.get('mode'),
        'collector_available': controller_ready if controller_source else (script.is_absolute() and script.is_file() and not script.is_symlink() and interpreter.is_absolute() and interpreter.is_file()),
        'feishu_mode': config.FEISHU_CONFIG.get('mode'),
        'feishu_connection': 'not_verified',
        'notifications_configured': bool(config.SMTP_CONFIG.get('enabled')),
        'cycle_notifications_enabled': False,
        'controller_reads_enabled': bool(config.ARUBA_CONFIG.get('enabled')),
        'controller_writes_enabled': bool(getattr(config, 'CONTROLLER_WRITES_ENABLED', False)),
        'controller_apis_configured': bool(config.ARUBA_CONFIG.get('enabled')),
        'controller_connection': 'not_verified',
        'configured_before_overlay': dict(getattr(config, 'CONFIGURED_CAPABILITIES', {})),
        'disabled_reason': 'unknown_external_permissions',
    }


def require_capabilities(config):
    from run_cycle import CycleError
    value = capability_status(config)
    if not value['pdf_ready']:
        raise CycleError('PDF_DEPENDENCY_MISSING', '必需PDF渲染依赖不可用，未继续审计')
    if value['ttl_enabled'] and not value['ping_binary_present']:
        raise CycleError('PING_DEPENDENCY_MISSING', '已启用TTL探测但ping不可用，未继续审计')
