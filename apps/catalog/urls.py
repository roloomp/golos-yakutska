from django.urls import path

from .views import authoring, browse, cabinet, corrections, discussion, moderation

app_name = "catalog"

urlpatterns = [
    path("", browse.index, name="index"),
    path("statistics/", browse.statistics, name="statistics"),
    path("photos/<int:pk>/", browse.photo, name="photo"),
    path("<int:pk>/comment/", discussion.comment, name="comment"),
    path("<int:pk>/comments/<int:comment_id>/", browse.comment_detail, name="comment_detail"),
    path("<int:pk>/comments/<int:comment_id>/edit/", discussion.edit_comment, name="edit_comment"),
    path("<int:pk>/comments/<int:comment_id>/delete/", discussion.delete_comment, name="delete_comment"),
    path("<int:pk>/comments/<int:comment_id>/report/", discussion.report_comment, name="report_comment"),
    path("moderation/comments/<int:pk>/", discussion.review_comment, name="review_comment"),
    path("moderation/reports/", discussion.comment_reports, name="comment_reports"),
    path("moderation/reports/<int:pk>/", discussion.review_comment_report, name="review_comment_report"),
    path("mine/", cabinet.mine, name="mine"),
    path("favorites/", cabinet.favorites, name="favorites"),
    path("new/suggestion/", authoring.suggestion, name="suggestion"),
    path("new/geocode/", authoring.geocode, name="geocode"),
    path("new/", authoring.create, name="create"),
    path("moderation/", moderation.queue, name="queue"),
    path("<int:pk>/", browse.detail, name="detail"),
    path("<int:pk>/favorite/", cabinet.favorite, name="favorite"),
    path("<int:pk>/edit/", authoring.edit, name="edit"),
    path("<int:pk>/submit/", authoring.submit, name="submit"),
    path("<int:pk>/submit/preview/", authoring.submission_preview, name="submission_preview"),
    path("<int:pk>/moderate/", moderation.moderate, name="moderate"),
    path("<int:pk>/classify/", moderation.classify, name="classify"),
    path("<int:pk>/merge/", moderation.merge, name="merge"),
    path("<int:pk>/corrections/", corrections.history, name="corrections"),
    path("<int:pk>/corrections/<int:correction_id>/", corrections.review, name="correction_review"),
]
