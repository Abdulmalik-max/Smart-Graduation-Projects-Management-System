import json
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import transaction

from accounts.models import Department, User
from projects.models import Project, Proposal, Team, TeamMember

DATASET_PATH = (
    Path(settings.BASE_DIR) / "ai_engine" / "data" / "mashrooi_dataset.json"
)


class Command(BaseCommand):
    help = "Idempotently seed the Mashrooi AI benchmark dataset from ai_engine/data/mashrooi_dataset.json."

    def add_arguments(self, parser):
        parser.add_argument(
            "--reset",
            action="store_true",
            help="Remove previously seeded benchmark records before re-seeding.",
        )

    @transaction.atomic
    def handle(self, *args, **options):
        with open(DATASET_PATH, encoding="utf-8") as fh:
            dataset = json.load(fh)

        sup_emails = [s["email"] for s in dataset["supervisors"]]
        hist_emails = [
            f"benchmark_hist_{h['id']}@su.edu.ye"
            for h in dataset["historical_proposals"]
        ]
        load_emails = [
            f"benchmark_load_{s_idx}_{i}@su.edu.ye"
            for s_idx, sup_data in enumerate(dataset["supervisors"])
            for i in range(sup_data.get("active_load", 0))
        ]
        all_student_emails = hist_emails + load_emails

        if options["reset"]:
            Project.objects.filter(
                proposal__team__leader__email__in=all_student_emails
            ).delete()
            Proposal.objects.filter(team__leader__email__in=all_student_emails).delete()
            Team.objects.filter(leader__email__in=all_student_emails).delete()
            deleted_users, _ = User.objects.filter(
                email__in=(sup_emails + all_student_emails)
            ).delete()
            self.stdout.write(
                self.style.WARNING(f"Reset complete (removed {deleted_users} benchmark records).")
            )

        counts = {
            "departments": 0,
            "supervisors": 0,
            "students": 0,
            "teams": 0,
            "proposals": 0,
            "projects": 0,
        }

        # 1. Seed Departments & Supervisors
        supervisors_by_email = {}
        for s_idx, sup_data in enumerate(dataset["supervisors"]):
            dept, dept_created = Department.objects.get_or_create(
                name=sup_data["department"]
            )
            if dept_created:
                counts["departments"] += 1

            sup, sup_created = User.objects.get_or_create(
                email=sup_data["email"],
                defaults={
                    "full_name": sup_data["full_name"],
                    "role": User.Role.SUPERVISOR,
                    "status": User.Status.ACTIVE,
                    "department": dept,
                    "academic_degree": sup_data["academic_degree"],
                    "expertise": sup_data["expertise"],
                    "max_supervision_load": sup_data["max_supervision_load"],
                },
            )
            if sup_created:
                sup.set_unusable_password()
                sup.save(update_fields=["password"])
                counts["supervisors"] += 1
            supervisors_by_email[sup_data["email"]] = (s_idx, sup, sup_data, dept)

        # 2. Seed Historical Proposals & Teams
        for hist in dataset["historical_proposals"]:
            leader_email = f"benchmark_hist_{hist['id']}@su.edu.ye"
            leader, leader_created = User.objects.get_or_create(
                email=leader_email,
                defaults={
                    "full_name": f"{hist['team_name']} Leader",
                    "role": User.Role.STUDENT,
                    "status": User.Status.ACTIVE,
                },
            )
            if leader_created:
                leader.set_unusable_password()
                leader.save(update_fields=["password"])
                counts["students"] += 1

            team, team_created = Team.objects.get_or_create(
                name=hist["team_name"],
                defaults={"leader": leader},
            )
            if team_created:
                counts["teams"] += 1
            team.add_member(leader, status=TeamMember.Status.APPROVED)

            _, prop_created = Proposal.objects.get_or_create(
                team=team,
                title=hist["title"],
                defaults={
                    "domain": hist["domain"],
                    "abstract": hist["abstract"],
                    "status": Proposal.Status.APPROVED,
                },
            )
            if prop_created:
                counts["proposals"] += 1

        # 3. Seed Active Load Projects per Supervisor
        for sup_email, (s_idx, sup, sup_data, dept) in supervisors_by_email.items():
            for i in range(sup_data.get("active_load", 0)):
                leader_email = f"benchmark_load_{s_idx}_{i}@su.edu.ye"
                leader, leader_created = User.objects.get_or_create(
                    email=leader_email,
                    defaults={
                        "full_name": f"Load Leader {s_idx}-{i + 1}",
                        "role": User.Role.STUDENT,
                        "status": User.Status.ACTIVE,
                        "department": dept,
                    },
                )
                if leader_created:
                    leader.set_unusable_password()
                    leader.save(update_fields=["password"])
                    counts["students"] += 1

                team_name = f"Benchmark Load {sup_data['department']} {s_idx}-{i + 1}"
                team, team_created = Team.objects.get_or_create(
                    name=team_name,
                    defaults={"leader": leader},
                )
                if team_created:
                    counts["teams"] += 1
                team.add_member(leader, status=TeamMember.Status.APPROVED)

                prop_title = f"[Benchmark Load] {sup_data['department']} Project {s_idx}-{i + 1}"
                prop, prop_created = Proposal.objects.get_or_create(
                    team=team,
                    title=prop_title,
                    defaults={
                        "domain": sup_data["department"],
                        "abstract": f"Active supervision load placeholder for {sup.full_name}.",
                        "status": Proposal.Status.APPROVED,
                    },
                )
                if prop_created:
                    counts["proposals"] += 1

                _, proj_created = Project.objects.get_or_create(
                    proposal=prop,
                    defaults={
                        "team": team,
                        "supervisor": sup,
                        "status": Project.Status.IN_PROGRESS,
                    },
                )
                if proj_created:
                    counts["projects"] += 1

        self.stdout.write(
            self.style.SUCCESS(
                "Seeded benchmark dataset: "
                + ", ".join(f"{k}={v}" for k, v in counts.items())
            )
        )
