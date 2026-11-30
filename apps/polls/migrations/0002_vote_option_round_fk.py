from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("polls", "0001_initial")]

    operations = [
        migrations.RunSQL(
            sql="""
                ALTER TABLE polls_vote ADD CONSTRAINT polls_vote_option_round_fk
                FOREIGN KEY (option_id, round_id) REFERENCES polls_votingoption (id, round_id)
            """,
            reverse_sql="ALTER TABLE polls_vote DROP CONSTRAINT polls_vote_option_round_fk",
        ),
    ]
