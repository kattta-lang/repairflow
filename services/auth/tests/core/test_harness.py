# Шаблон сервісу (templates/service). У сервісах цей файл згенеровано — не редагувати.
"""Тести самої тестової обв'язки: кожен тест отримує власну тимчасову базу."""


async def test_temp_database_is_isolated(pool):
    name = await pool.fetchval("select current_database()")
    assert name.startswith("test_")
