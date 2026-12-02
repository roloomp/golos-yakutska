from .models import Review


def ensure_demo_review(initiative, reviewer):
    review, _ = Review.objects.get_or_create(initiative=initiative, reviewer=reviewer, is_demo=True)
    return review
