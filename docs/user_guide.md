# Admissions and revenue dashboard: user guide

The dashboard answers four questions from one trusted set of numbers, refreshed every
Monday morning: how the admissions funnel converts, what marketing costs per student, how
much of the fees have been collected, and how long people take to apply and pay.

**Open it** at the address your team was given and sign in. Admissions staff see the
**Admissions funnel** and **Marketing efficiency** pages; Finance also sees **Revenue**.

## On every page

- **Top line.** *Data last refreshed* is when the figures were last updated. *Latest
  pipeline run* says whether the most recent update worked. A red ✕ means it failed and you
  are looking at the previous week's figures; an amber "!" means a data check raised a
  warning (see "When a number looks wrong").
- **Filters** (one row, kept as you move between pages): date range, intake and program.
  Leave a filter empty to include everything.
  - *Funnel and Revenue*: all three filters apply. Dates are the date of each step (lead
    created, application made, payment made).
  - *Marketing*: the date range only. Spend is reported per channel and month, so it cannot
    be split by intake or program.
- **Each chart** has *Show the numbers as a table*, with the exact figures. Hover over a
  bar or point for its details. Tiles show rounded figures (KES 210.0K = 210,000).

## What each number means

All money is in Kenya shillings. US-dollar payments and spend are converted at a fixed
**KES 129 per USD**. A *person* is one email address (ignoring capitals and "+" tags), or
one phone number when there is no email, so a person who enquired twice counts once.

**Admissions funnel**

| Metric | Definition |
| --- | --- |
| Leads | People who enquired, each counted once (their most recently updated enquiry). Under *intake*, a lead counts towards the first intake starting at least 14 days after they enquired. *Program* is the one they were interested in. |
| Applications | Applications made, under the intake and program applied for. |
| Admitted | Applications offered a place: admitted, enrolled, or admitted and later withdrew. |
| Paying students | Applications with at least one payment. A refund is not a payment. |
| Conversion % | Each step divided by the step before; *Lead to paid* is paying students ÷ leads. |
| Channel | Where the person's lead came from. *(no lead)*: applied without enquiring first. |
| Time to convert | Median days from a person's first enquiry to their application, and from the application to their first payment. Hover for the 90th percentile (9 in 10 people are at least this fast). People who never enquired, or have not paid, are left out of the step they lack. |

Software Engineering was renamed Full-Stack Software Engineering on 1 March 2026; both
appear under the new name.

**Marketing efficiency** (paid channels only: Facebook, Google Ads, Instagram, LinkedIn, TikTok)

| Metric | Definition |
| --- | --- |
| Spend | Campaign spend reported for the month. |
| Cost per lead | Spend ÷ people whose lead was created that month on that channel. |
| Cost per enrolled student | Spend ÷ those same people who went on to enrol. Students are credited to the month they first enquired, so recent months look expensive until their leads finish converting. |
| 3-month rolling | The month and the two before it added together: their spend ÷ their leads (or enrolled students). Months with no spend reported are left out. |
| Hollow point | At least one campaign reported no spend that month: the cost shown is too low. |

**Revenue** (Finance only)

| Metric | Definition |
| --- | --- |
| Expected fees | The fee of every enrolled student, at the price on their application date (Software Engineering KES 200,000 before the rename, Full-Stack KES 210,000 after). |
| Collected | What enrolled students have paid, minus refunds to them. |
| Outstanding | Each enrolled student's fee minus what they have paid, never below zero, added up. Up to KES 5 counts as paid: rounding from currency conversion. |
| Collection rate | (Expected − Outstanding) ÷ Expected. |
| Kept from withdrawals | What students who withdrew paid, minus their refunds. Not part of Collected. |
| All collections | Collected + Kept from withdrawals: all payments minus all refunds for the intake. This is the figure to compare with Finance's own collections. |
| Unallocated | Payments that match no known application, so have no intake. Included in monthly collections when no intake or program is selected. |
| Net collections by month | Payments minus refunds, by the month paid. |

## When a number looks wrong

1. **Check the top line.** A failed run or a red data check means the figures may be stale
   or affected; the data team has already been alerted.
2. **Check the filters and dates.** Most surprises are a filter still set from earlier, or
   comparing different date bases (application date here, payment date in a bank report).
3. **Check the known gaps:** the newest intakes are still converting and paying; hollow
   points mark incomplete spend; Collected excludes withdrawn students and unallocated
   payments (use *All collections* to compare with Finance); USD is converted at KES 129.
4. **Still wrong?** Email the data team with a screenshot, the filters you used, the number
   you expected and where it came from. We reply within one working day, and the dashboard
   shows a note on affected figures until they are fixed.
