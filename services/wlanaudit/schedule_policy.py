"""Shanghai calendar slots. No I/O, tzdata, timers, or process creation."""
from datetime import datetime, timedelta, timezone


SHANGHAI = timezone(timedelta(hours=8), 'Asia/Shanghai')


class WorkingHoursSchedule:
    """One nominal slot per configured hour, accepted only in its short grace."""

    def __init__(self, config):
        if config.get('time_zone', 'Asia/Shanghai') != 'Asia/Shanghai':
            raise ValueError('Working-hours scheduling requires Asia/Shanghai')
        hours = config.get('hours', list(range(10, 19)))
        if not isinstance(hours, (list, tuple)) or not hours or any(
                type(hour) is not int or not 0 <= hour <= 23 for hour in hours):
            raise ValueError('Schedule hours must be a non-empty list of hours 0..23')
        self.hours = tuple(sorted(set(hours)))
        self.grace_seconds = int(config.get('trigger_grace_seconds', 60))
        if not 1 <= self.grace_seconds <= 60:
            raise ValueError('Schedule trigger grace must be between 1 and 60 seconds')
        if int(config.get('interval_seconds', 3600)) != 3600:
            raise ValueError('Working-hours slots require interval_seconds=3600')

    def due_slot(self, now):
        local = datetime.fromtimestamp(now, SHANGHAI)
        slot = local.replace(minute=0, second=0, microsecond=0)
        if slot.hour in self.hours and 0 <= now - slot.timestamp() < self.grace_seconds:
            return slot.isoformat(timespec='seconds')
        return None

    def validate_slot(self, value):
        try:
            slot = datetime.fromisoformat(value)
        except (TypeError, ValueError) as exc:
            raise ValueError('Invalid persisted schedule slot') from exc
        if (slot.utcoffset() != timedelta(hours=8) or slot.hour not in self.hours
                or slot.minute or slot.second or slot.microsecond
                or slot.isoformat(timespec='seconds') != value):
            raise ValueError('Invalid persisted schedule slot')
        return value

    def next_run_at(self, now, last_triggered_slot=None):
        if last_triggered_slot is not None:
            self.validate_slot(last_triggered_slot)
        local = datetime.fromtimestamp(now, SHANGHAI)
        # A clock rollback must not replay slots at or below the durable high water mark.
        first_day = local.date()
        if last_triggered_slot is not None:
            first_day = max(first_day, datetime.fromisoformat(last_triggered_slot).date())
        for offset in (0, 1):
            day = first_day + timedelta(days=offset)
            for hour in self.hours:
                slot = datetime(day.year, day.month, day.day, hour, tzinfo=SHANGHAI)
                value = slot.isoformat(timespec='seconds')
                if last_triggered_slot is not None and value <= last_triggered_slot:
                    continue
                # During grace, report the nominal hour eligible for immediate dispatch.
                if now < slot.timestamp() + self.grace_seconds:
                    return value
        raise RuntimeError('No next hourly schedule slot')
