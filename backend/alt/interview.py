"""The interview form. The UI renders whatever is listed here, in this order."""

from __future__ import annotations

from .schemas import InterviewQuestion as Q
from .schemas import QuestionOption as O


def _options(**pairs: str) -> list[O]:
    return [O(value=value, label=label) for value, label in pairs.items()]


QUESTIONS: list[Q] = [
    Q(
        id="goal",
        title="What do you want to build?",
        type="single",
        required=True,
        options=_options(
            detection="Object detection",
            counting="Object counting",
            ppe="PPE compliance (helmets, vests and so on)",
            intrusion="Restricted area or intrusion",
            other="Something else",
        ),
    ),
    Q(
        id="goal_note",
        title="Describe the job in a sentence",
        type="text",
        help="For example: count people without a helmet near the forklifts.",
    ),
    Q(
        id="objects",
        title="Which objects should the model find?",
        type="objects",
        help="You can leave this empty. AL&T suggests classes from your frames.",
    ),
    Q(id="label_occluded", title="Label objects that are partly hidden?", type="bool"),
    Q(id="label_truncated", title="Label objects cut off by the edge of the image?", type="bool"),
    Q(
        id="min_object_px",
        title="Smallest object to label (pixels)",
        type="number",
        help="Smaller objects are ignored.",
    ),
    Q(
        id="lighting",
        title="Lighting",
        type="multi",
        options=_options(day="Day", night="Night", ir="Infrared (IR)", indoor="Indoor"),
    ),
    Q(
        id="camera_angle",
        title="Camera angle",
        type="single",
        options=_options(mixed="Mixed", overhead="Straight down", high_angle="High angle", eye_level="Eye level"),
    ),
    Q(
        id="deploy_target",
        title="Where will the model run?",
        type="single",
        options=_options(undecided="Not decided", edge="Edge device", server_gpu="Server with a GPU", cpu="CPU only"),
    ),
    Q(id="target_fps", title="Target frames per second", type="number", help="Leave empty if you have no target."),
    Q(
        id="priority",
        title="What matters more?",
        type="single",
        options=_options(speed="Speed", balanced="Balanced", accuracy="Accuracy"),
    ),
]
