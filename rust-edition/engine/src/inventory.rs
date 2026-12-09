use crate::BlockId;

pub const HOTBAR_SLOTS: usize = 9;
pub const INVENTORY_SLOTS: usize = 36;
pub const MAX_STACK: u8 = 64;

#[derive(Clone, Copy, Debug, Eq, Hash, PartialEq)]
pub enum ItemId {
    GrassBlock,
    DirtBlock,
    StoneBlock,
    OakLog,
    Leaves,
    OakPlanks,
    Stick,
}

impl ItemId {
    pub(crate) fn save_code(self) -> u8 {
        match self {
            Self::GrassBlock => 0,
            Self::DirtBlock => 1,
            Self::StoneBlock => 2,
            Self::OakLog => 3,
            Self::Leaves => 4,
            Self::OakPlanks => 5,
            Self::Stick => 6,
        }
    }

    pub(crate) fn from_save_code(code: u8) -> Option<Self> {
        Some(match code {
            0 => Self::GrassBlock,
            1 => Self::DirtBlock,
            2 => Self::StoneBlock,
            3 => Self::OakLog,
            4 => Self::Leaves,
            5 => Self::OakPlanks,
            6 => Self::Stick,
            _ => return None,
        })
    }

    pub fn from_block(block: BlockId) -> Option<Self> {
        match block {
            BlockId::Grass => Some(Self::GrassBlock),
            BlockId::Dirt => Some(Self::DirtBlock),
            BlockId::Stone => Some(Self::StoneBlock),
            BlockId::OakLog => Some(Self::OakLog),
            BlockId::Leaves => Some(Self::Leaves),
            BlockId::OakPlanks => Some(Self::OakPlanks),
            BlockId::Air | BlockId::Bedrock => None,
        }
    }

    pub fn placeable_block(self) -> Option<BlockId> {
        match self {
            Self::GrassBlock => Some(BlockId::Grass),
            Self::DirtBlock => Some(BlockId::Dirt),
            Self::StoneBlock => Some(BlockId::Stone),
            Self::OakLog => Some(BlockId::OakLog),
            Self::Leaves => Some(BlockId::Leaves),
            Self::OakPlanks => Some(BlockId::OakPlanks),
            Self::Stick => None,
        }
    }

    pub fn display_name(self) -> &'static str {
        match self {
            Self::GrassBlock => "Grass Block",
            Self::DirtBlock => "Dirt",
            Self::StoneBlock => "Stone",
            Self::OakLog => "Oak Log",
            Self::Leaves => "Oak Leaves",
            Self::OakPlanks => "Oak Planks",
            Self::Stick => "Stick",
        }
    }
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct ItemStack {
    pub item: ItemId,
    pub count: u8,
}

#[derive(Clone, Debug)]
pub struct Inventory {
    slots: [Option<ItemStack>; INVENTORY_SLOTS],
    selected_hotbar: usize,
}

impl Default for Inventory {
    fn default() -> Self {
        Self::new()
    }
}

impl Inventory {
    pub fn new() -> Self {
        Self {
            slots: [None; INVENTORY_SLOTS],
            selected_hotbar: 0,
        }
    }

    pub(crate) fn saved_slots(&self) -> [Option<ItemStack>; INVENTORY_SLOTS] {
        self.slots
    }

    pub(crate) fn from_saved_slots(
        selected_hotbar: usize,
        slots: [Option<ItemStack>; INVENTORY_SLOTS],
    ) -> Option<Self> {
        if selected_hotbar >= HOTBAR_SLOTS
            || slots
                .iter()
                .flatten()
                .any(|stack| stack.count == 0 || stack.count > MAX_STACK)
        {
            return None;
        }
        Some(Self {
            slots,
            selected_hotbar,
        })
    }

    pub fn slot(&self, index: usize) -> Option<ItemStack> {
        self.slots.get(index).copied().flatten()
    }

    pub fn selected_hotbar(&self) -> usize {
        self.selected_hotbar
    }

    pub fn select_hotbar(&mut self, index: usize) -> bool {
        if index >= HOTBAR_SLOTS {
            return false;
        }
        self.selected_hotbar = index;
        true
    }

    pub fn selected_item(&self) -> Option<ItemId> {
        self.slot(self.selected_hotbar).map(|stack| stack.item)
    }

    pub fn selected_block(&self) -> Option<BlockId> {
        self.selected_item()?.placeable_block()
    }

    pub fn selected_count(&self) -> u8 {
        self.slot(self.selected_hotbar)
            .map_or(0, |stack| stack.count)
    }

    pub fn count_item(&self, item: ItemId) -> u16 {
        self.slots
            .iter()
            .flatten()
            .filter(|stack| stack.item == item)
            .map(|stack| stack.count as u16)
            .sum()
    }

    pub fn can_add(&self, item: ItemId, count: u16) -> bool {
        let stack_capacity: u16 = self
            .slots
            .iter()
            .flatten()
            .filter(|stack| stack.item == item)
            .map(|stack| MAX_STACK as u16 - stack.count as u16)
            .sum();
        let empty_capacity =
            self.slots.iter().filter(|slot| slot.is_none()).count() as u16 * MAX_STACK as u16;
        stack_capacity + empty_capacity >= count
    }

    /// Adds as much as fits and returns the number of items left over.
    pub fn add(&mut self, item: ItemId, mut count: u16) -> u16 {
        for stack in self.slots.iter_mut().flatten() {
            if stack.item != item || count == 0 {
                continue;
            }
            let space = MAX_STACK.saturating_sub(stack.count) as u16;
            let amount = space.min(count) as u8;
            stack.count += amount;
            count -= amount as u16;
        }

        for slot in &mut self.slots {
            if count == 0 {
                break;
            }
            if slot.is_some() {
                continue;
            }
            let amount = (MAX_STACK as u16).min(count) as u8;
            *slot = Some(ItemStack {
                item,
                count: amount,
            });
            count -= amount as u16;
        }
        count
    }

    pub fn add_block(&mut self, block: BlockId, count: u16) -> u16 {
        match ItemId::from_block(block) {
            Some(item) => self.add(item, count),
            None => count,
        }
    }

    pub fn remove(&mut self, item: ItemId, count: u16) -> bool {
        if self.count_item(item) < count {
            return false;
        }
        let mut remaining = count;
        for slot in &mut self.slots {
            let Some(mut stack) = *slot else { continue };
            if stack.item != item || remaining == 0 {
                continue;
            }
            let amount = (stack.count as u16).min(remaining) as u8;
            stack.count -= amount;
            remaining -= amount as u16;
            *slot = (stack.count > 0).then_some(stack);
        }
        true
    }

    /// Consumes one selected placeable item and returns its block type.
    pub fn consume_selected_block(&mut self) -> Option<BlockId> {
        let mut stack = self.slots[self.selected_hotbar]?;
        let block = stack.item.placeable_block()?;
        stack.count -= 1;
        self.slots[self.selected_hotbar] = (stack.count > 0).then_some(stack);
        Some(block)
    }

    /// Performs one simple 2x2 crafting recipe from inventory materials.
    /// One oak log crafts four planks; two planks craft four sticks.
    pub fn craft_once(&mut self) -> Option<ItemStack> {
        if self.count_item(ItemId::OakLog) >= 1 && self.can_add(ItemId::OakPlanks, 4) {
            self.remove(ItemId::OakLog, 1);
            self.add(ItemId::OakPlanks, 4);
            return Some(ItemStack {
                item: ItemId::OakPlanks,
                count: 4,
            });
        }
        if self.count_item(ItemId::OakPlanks) >= 2 && self.can_add(ItemId::Stick, 4) {
            self.remove(ItemId::OakPlanks, 2);
            self.add(ItemId::Stick, 4);
            return Some(ItemStack {
                item: ItemId::Stick,
                count: 4,
            });
        }
        None
    }
}
