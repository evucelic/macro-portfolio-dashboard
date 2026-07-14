from config import SECTOR_ETFS, SECTORS_CSV


def update_sector_data(filepath=SECTORS_CSV):
    raise NotImplementedError(f"Fetch {len(SECTOR_ETFS)} sector ETFs to {filepath}")


def sector_performance(filepath=SECTORS_CSV):
    raise NotImplementedError
