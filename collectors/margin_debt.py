from config import MARGIN_DEBT_CSV


def update_margin_debt_data(filepath=MARGIN_DEBT_CSV):
    raise NotImplementedError(f"Download FINRA margin statistics to {filepath}")


def margin_history(filepath=MARGIN_DEBT_CSV):
    raise NotImplementedError
