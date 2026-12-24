# Model card

**Purpose:** estimate the chance that a player reaches a full-game PRA milestone (10, 15, 20 and so on), given that they play.
**Not for:** automatic betting, stake sizes, other statistics, or players with fewer than 8 earlier games.

## How a forecast is made

1. **Minutes.** A regression on recent minutes, rest, role, expected margin, and minutes left by absent teammates.
2. **Production per minute.** Separate models for points, rebounds and assists, using recent rates pulled toward the league average,
   opponent and position, pace, and usage left by absent teammates. A linear and a boosted version compete, and validation picks one.
3. **Simulation.** Each game is played 50,000 times as a whole. Margin, overtime, blowouts, minutes and production vary together. Team
   minutes add up to 240, or 265 with one overtime.
4. **Calibration.** A small correction learned only from earlier games the model had not seen.
5. **Uncertain teammates.** A questionable teammate is simulated both playing and out. The less favourable answer decides eligibility.

Same-game legs are counted together within the simulated games, so their correlation is included. Different games are treated as
independent, so their chances are multiplied.

## Probability and confidence are separate

Confidence is high, medium or low, from the number of games, how much minutes vary, time away, and the width of the uncertainty range. A
75% estimate can have low confidence, and then it cannot join a ticket.

## Known limits

- Only an invented league has been used for validation so far. See [validation](validation.md).
- Past absences are worked out from who did not play. Historical injury reports are not used in training.
- No player tracking, on/off data, lineup news or minutes limits.
- The market spread is used when stored in time. The market total is not used.
- Rookies, trades, coaching changes and returns from long absences are harder to predict than the averages suggest.
- Different games are assumed independent. A league-wide shift in scoring would affect all of them together.
