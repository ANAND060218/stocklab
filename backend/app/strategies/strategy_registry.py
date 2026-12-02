"""
Strategy Registry - Strategy discovery and lifecycle management
"""

import logging
from typing import Dict, Type, List, Any, Optional
from dataclasses import dataclass
import importlib
import inspect

from .base_strategy import BaseStrategy

logger = logging.getLogger(__name__)


@dataclass
class StrategyInfo:
    """Information about a registered strategy."""
    name: str
    class_name: str
    module: str
    description: str
    category: str
    default_params: Dict[str, Any]
    min_candles: int


class StrategyRegistry:
    """
    Central registry for all trading strategies.
    
    Handles:
    - Strategy registration
    - Strategy discovery
    - Strategy instantiation
    - Strategy lifecycle
    """
    
    _instance = None
    
    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._strategies: Dict[str, StrategyInfo] = {}
            cls._instance._instances: Dict[str, BaseStrategy] = {}
        return cls._instance
    
    def register(self, name: str, strategy_class: Type[BaseStrategy], 
                 description: str = "", category: str = "custom",
                 default_params: Dict[str, Any] = None,
                 min_candles: int = 50) -> None:
        """Register a strategy."""
        info = StrategyInfo(
            name=name,
            class_name=strategy_class.__name__,
            module=strategy_class.__module__,
            description=description,
            category=category,
            default_params=default_params or {},
            min_candles=min_candles
        )
        
        self._strategies[name] = info
        logger.info(f"Registered strategy: {name}")
    
    def get_strategy_class(self, name: str) -> Type[BaseStrategy]:
        """Get strategy class by name."""
        if name not in self._strategies:
            raise ValueError(f"Strategy '{name}' not found")
        
        info = self._strategies[name]
        module = importlib.import_module(info.module)
        return getattr(module, info.class_name)
    
    def create_strategy(self, name: str, config: Dict[str, Any]) -> BaseStrategy:
        """Create strategy instance."""
        strategy_class = self.get_strategy_class(name)
        instance = strategy_class(config)
        return instance
    
    def get_available_strategies(self) -> List[Dict[str, Any]]:
        """List all registered strategies."""
        return [
            {
                'name': info.name,
                'description': info.description,
                'category': info.category,
                'default_params': info.default_params,
                'min_candles': info.min_candles
            }
            for info in self._strategies.values()
        ]
    
    def list_by_category(self, category: str) -> List[str]:
        """List strategies by category."""
        return [
            name for name, info in self._strategies.items()
            if info.category == category
        ]


# Global registry
registry = StrategyRegistry()


def get_registry() -> StrategyRegistry:
    """Get the global strategy registry."""
    return registry
