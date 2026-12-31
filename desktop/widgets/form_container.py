# -*- coding: utf-8 -*-
"""表单限宽居中容器。

表单控件按内容设置最大宽度，整个表单区限制在 WIDTH_FORM_MAX 内并水平居中；
页面中的表格仍放在容器外，继续铺满可用宽度。
"""

from PyQt5.QtWidgets import QWidget, QHBoxLayout

from .. import theme as T


class FormContainer(QWidget):
    def __init__(self, content, max_width=None, parent=None):
        super(FormContainer, self).__init__(parent)
        self._content = content
        self._max_width = int(max_width or T.WIDTH_FORM_MAX)
        content.setMaximumWidth(self._max_width)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        # 内容给大伸缩权重，宽度不足时先占满可用空间，超过上限后余量留给两侧
        layout.addStretch(1)
        layout.addWidget(content, 1000)
        layout.addStretch(1)
