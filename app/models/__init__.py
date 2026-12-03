"""Все таблицы. Импорт отсюда регистрирует их в Base.metadata."""
from .org import Branch, Setting, Lift, OrderCounter  # noqa: F401
from .staff import (  # noqa: F401
    Role, Permission, RolePermission, User, UserPermission,
    StaffCard, AccessPoint, AttendanceEvent, AttendanceAck, AttendanceDecision, AttendanceLeave,
)
from .payroll import (  # noqa: F401
    PayScheme, PaySchemeLine, UserPayScheme, PartGroup, PartGroupItem, PayBonus,
    PayrollAccrual, PayrollPayout, PayWeek, PayWeekPerson, PayrollAccess,
)
from .orders import (  # noqa: F401
    Client, ClientPhone, Vehicle, WorkOrder, WoStatusHistory, WoPhoto, WoFinding,
    WoWork, WoPart, WoWorkSession, ClientEvent, Notification, OrderAccess, OrderReopen, OrderMessage, OrderMaster, OrderHandover, ClientAccess,
)
from .stock import (  # noqa: F401
    PartCatalog, Location, StockItem, StockPhoto, StockMovement,
    Supplier, Purchase, PurchaseLine, IssueRequest, IssueRequestLine, ChemRequest, StockCategory, PartFit, Brand, StockKeep, PartLeftover, StockLoss,
)
from .money import Payment, AuditLog, CashHandover, Expense  # noqa: F401
from .tools import Tool, ToolMove, ToolCheck, ToolCheckLine, ToolRequest, ToolCabinet, ToolShelf  # noqa: F401
from .razbor import Donor, DonorPhoto, UsedSale, RazborMake, RazborModel, RazborCategory, Carrier, RazborPrice, SiteNew, SiteNewPhoto, SiteOrder, SiteOrderLine  # noqa: F401
from .schedule import Appointment, MasterQueue, MasterQueueRequest  # noqa: F401
from .wash import WashService, WashBox, WashQueueRequest  # noqa: F401
