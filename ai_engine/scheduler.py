from datetime import datetime, timedelta, time
from django.db.models import Q
from projects.models import Defense, DefenseCommittee


class ConflictFreeDefenseScheduler:
    """
        - Automated scheduling engine that checks room, supervisor, and committee availability,
        - detects time slot collisions, and suggests conflict-free alternative slots (UC-18).
    """

    WORKING_HOURS = [
        time(8, 0), time(9, 30), time(11, 0),
        time(13, 0), time(14, 30)
    ]
    SLOT_DURATION_MINUTES = 90

    @classmethod
    def check_conflicts(
        cls,
        defense_date,
        defense_time,
        room: str,
        committee_user_ids: list,
        supervisor_id,
        exclude_defense_id=None
    ) -> list[str]:
        """Returns a list of conflict descriptions for a proposed defense slot."""
        conflicts = []
        qs = Defense.objects.exclude(status="CANCELLED")
        if exclude_defense_id:
            qs = qs.exclude(defense_id=exclude_defense_id)

        # 1. Check Room Conflict
        room_busy = qs.filter(defense_date=defense_date, defense_time=defense_time, room__iexact=room).exists()
        if room_busy:
            conflicts.append(f"Room '{room}' is already booked on {defense_date} at {defense_time}.")

        # 2. Check Supervisor & Committee Availability (UC-18)
        all_participants = set(committee_user_ids)
        if supervisor_id:
            all_participants.add(supervisor_id)

        conflicting_defenses = qs.filter(defense_date=defense_date, defense_time=defense_time)
        for d in conflicting_defenses:
            assigned_members = set(d.committee_members.values_list("member_id", flat=True))
            if d.project.supervisor_id:
                assigned_members.add(d.project.supervisor_id)

            overlapping = all_participants.intersection(assigned_members)
            if overlapping:
                conflicts.append(
                    f"One or more committee members/supervisors already have a defense scheduled at {defense_date} {defense_time}."
                )
                break

        return conflicts

    @classmethod
    def suggest_alternative_slots(
        cls,
        target_date,
        room: str,
        committee_user_ids: list,
        supervisor_id
    ) -> list[dict]:
        """Finds conflict-free alternative slots on the target date or subsequent days (UC-18)."""
        suggestions = []
        check_date = target_date

        for day_offset in range(5): # Check up to 5 consecutive working days
            current_date = check_date + timedelta(days=day_offset)
            # Skip Fridays/Weekends if needed, or check standard days
            if current_date.weekday() == 5: # Thursday / weekend adjustment in Yemen if applicable
                continue

            for slot_time in cls.WORKING_HOURS:
                conflicts = cls.check_conflicts(
                    defense_date=current_date,
                    defense_time=slot_time,
                    room=room,
                    committee_user_ids=committee_user_ids,
                    supervisor_id=supervisor_id
                )
                if not conflicts:
                    suggestions.append({
                        "date": current_date,
                        "time": slot_time,
                        "room": room,
                    })
                    if len(suggestions) >= 3:
                        return suggestions

        return suggestions