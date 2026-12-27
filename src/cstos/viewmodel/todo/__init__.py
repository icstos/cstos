"""视图模型层统一出口：任务管理视图模型契约、实现与纯 Python 基类。"""
from __future__ import annotations

from cstos.viewmodel.todo.base import ViewModel
from cstos.viewmodel.todo.ports import TodoViewModel
from cstos.viewmodel.todo.todo_vm import TodoViewModelImpl

__all__ = ["TodoViewModel", "TodoViewModelImpl", "ViewModel"]
